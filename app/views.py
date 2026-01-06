
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.models import User
from django.contrib.auth import authenticate, login, logout
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.views.decorators.csrf import csrf_protect
from django.db import transaction
from django.utils import timezone
from django.core.cache import cache
from datetime import timedelta
import re
import logging

from .models import Profile, HostedProject, Subscription, AuditLog
from .services.deployment_service import DeploymentService
from .services.github_sync_service import GitHubSyncService
from .services.project_control_service import ProjectControlService

logger = logging.getLogger(__name__)


def get_client_ip(request):
    """Get client IP address"""
    x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded_for:
        ip = x_forwarded_for.split(',')[0]
    else:
        ip = request.META.get('REMOTE_ADDR')
    return ip


def log_audit(user, project, action, success, request, details=''):
    """Log audit event"""
    try:
        AuditLog.objects.create(
            user=user,
            project=project,
            action=action,
            success=success,
            ip_address=get_client_ip(request),
            user_agent=request.META.get('HTTP_USER_AGENT', '')[:500],
            details=details
        )
    except Exception as e:
        logger.error(f"Failed to log audit: {e}")


def index(request):
    """Landing page"""
    return render(request, 'index.html')


@csrf_protect
def signup_view(request):
    """User registration with validation"""
    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        email = request.POST.get('email', '').strip()
        password = request.POST.get('password')
        confirm_password = request.POST.get('confirm_password')
        
        # Validation
        if not username or not email or not password:
            messages.error(request, 'All fields are required')
            return redirect('signup')
        
        if len(username) < 3:
            messages.error(request, 'Username must be at least 3 characters')
            return redirect('signup')
        
        if not re.match(r'^[a-zA-Z0-9_]+$', username):
            messages.error(request, 'Username can only contain letters, numbers, and underscores')
            return redirect('signup')
        
        if password != confirm_password:
            messages.error(request, 'Passwords do not match')
            return redirect('signup')
        
        if len(password) < 8:
            messages.error(request, 'Password must be at least 8 characters')
            return redirect('signup')
        
        if User.objects.filter(username=username).exists():
            messages.error(request, 'Username already exists')
            return redirect('signup')
        
        if User.objects.filter(email=email).exists():
            messages.error(request, 'Email already registered')
            return redirect('signup')
        
        try:
            # Create user
            user = User.objects.create_user(
                username=username,
                email=email,
                password=password
            )
            
            # Create profile
            Profile.objects.create(
                user=user,
                status='unauthorized'  # Admin must approve
            )
            
            logger.info(f"New user registered: {username}")
            messages.success(request, 'Account created! Please wait for admin approval.')
            return redirect('login')
            
        except Exception as e:
            logger.error(f"Signup error: {e}")
            messages.error(request, 'Registration failed. Please try again.')
            return redirect('signup')
    
    return render(request, 'signup.html')


@csrf_protect
def login_view(request):
    """User login with rate limiting"""
    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        password = request.POST.get('password')
        
        # Rate limiting
        ip = get_client_ip(request)
        login_key = f'login_attempts_{ip}'
        attempts = cache.get(login_key, 0)
        
        if attempts >= 5:
            messages.error(request, 'Too many login attempts. Please try again in 15 minutes.')
            return redirect('login')
        
        user = authenticate(request, username=username, password=password)
        
        if user is not None:
            # Check profile status
            if user.profile.status == 'suspended':
                messages.error(request, 'Your account has been suspended')
                return redirect('login')
            
            login(request, user)
            cache.delete(login_key)  # Clear login attempts
            
            logger.info(f"User logged in: {username}")
            
            if user.profile.status == 'authorized':
                return redirect('dashboard')
            else:
                return redirect('unknow')
        else:
            # Increment failed attempts
            cache.set(login_key, attempts + 1, 900)  # 15 minutes
            messages.error(request, 'Invalid username or password')
            return redirect('login')
    
    return render(request, 'login.html')


@login_required(login_url='login')
def unknow(request):
    """Unauthorized user page"""
    return render(request, 'unknow.html')


@login_required(login_url='login')
def dashboard(request):
    """User dashboard"""
    if request.user.profile.status != 'authorized':
        return redirect('unknow')
    
    projects = HostedProject.objects.filter(user=request.user).select_related('subscription_plan')
    
    # Check and update expiry status
    for project in projects:
        if project.check_and_update_expiry():
            messages.warning(
                request,
                f'Project "{project.project_name}" has expired. Please renew subscription.'
            )
    
    context = {
        'projects': projects,
        'can_create': request.user.profile.can_create_project(),
        'max_projects': request.user.profile.max_projects,
    }
    
    return render(request, 'dashboard.html', context)


@login_required(login_url='login')
@csrf_protect
def create_project(request):
    """Create new project"""
    if request.user.profile.status != 'authorized':
        return redirect('unknow')
    
    # Check project limit
    if not request.user.profile.can_create_project():
        messages.error(request, f'You have reached your project limit ({request.user.profile.max_projects})')
        return redirect('dashboard')
    
    subscriptions = Subscription.objects.all().order_by('plan_name', 'duration')
    
    if request.method == 'POST':
        project_name = request.POST.get('project_name', '').strip()
        github_url = request.POST.get('github_url', '').strip()
        subdomain = request.POST.get('subdomain', '').strip().lower()
        subscription_id = request.POST.get('subscription_plan')

        # Client information
        client_name = request.POST.get('client_name', '').strip()
        client_address = request.POST.get('client_address', '').strip()
        client_phone = request.POST.get('client_phone', '').strip()
        client_email = request.POST.get('client_email', '').strip()
        
        # Validation
        if not project_name or not github_url or not subdomain:
            messages.error(request, 'All fields are required')
            return redirect('create_project')
        
        if not client_name or not client_address or not client_phone:
            messages.error(request, 'Client name, address, and phone are required')
            return redirect('create_project')
        
        if len(project_name) < 3:
            messages.error(request, 'Project name must be at least 3 characters')
            return redirect('create_project')
        
        if len(client_name) < 2:
            messages.error(request, 'Client name must be at least 2 characters')
            return redirect('create_project')
        
        if len(client_phone) < 7:
            messages.error(request, 'Please enter a valid phone number')
            return redirect('create_project')
        
        # Validate email if provided
        if client_email:
            email_regex = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
            if not re.match(email_regex, client_email):
                messages.error(request, 'Please enter a valid email address')
                return redirect('create_project')
        
        if not re.match(r'^[a-z0-9-]+$', subdomain):
            messages.error(request, 'Subdomain can only contain lowercase letters, numbers, and hyphens')
            return redirect('create_project')
        
        if len(subdomain) < 3:
            messages.error(request, 'Subdomain must be at least 3 characters')
            return redirect('create_project')
        
        # Reserved subdomains
        reserved = ['www', 'api', 'admin', 'mail', 'ftp', 'blog', 'shop', 'store']
        if subdomain in reserved:
            messages.error(request, 'This subdomain is reserved')
            return redirect('create_project')
        
        if HostedProject.objects.filter(subdomain=subdomain).exists():
            messages.error(request, 'Subdomain already taken')
            return redirect('create_project')
        
        # Get subscription
        subscription = None
        expires_at = None
        
        if subscription_id:
            try:
                subscription = Subscription.objects.get(id=subscription_id)
                duration_days = subscription.get_duration_days()
                expires_at = timezone.now() + timedelta(days=duration_days)
            except Subscription.DoesNotExist:
                messages.error(request, 'Invalid subscription plan')
                return redirect('create_project')
        
        try:
            with transaction.atomic():
                # Create project
                project = HostedProject.objects.create(
                    user=request.user,
                    project_name=project_name,
                    github_url=github_url,
                    subdomain=subdomain,
                    subscription_plan=subscription,
                    expires_at=expires_at,
                    status='pending',
                    client_name=client_name,
                    client_address=client_address,
                    client_phone=client_phone,
                    client_email=client_email if client_email else None,
                )
                
                # Log audit
                log_audit(request.user, project, 'deploy', True, request, 
                         f"Started deployment of {project_name} for client {client_name}")
                
                # Deploy in background (you should use Celery for production)
                try:
                    deployer = DeploymentService(project)
                    success, logs = deployer.deploy()
                    
                    if success:
                        messages.success(request, 'Project deployed successfully!')
                    else:
                        messages.error(request, 'Deployment failed. Check project details for logs.')
                        log_audit(request.user, project, 'deploy', False, request, logs)
                        
                except Exception as e:
                    logger.error(f"Deployment error: {e}", exc_info=True)
                    messages.error(request, f'Deployment error: {str(e)}')
                    project.status = 'failed'
                    project.deployment_log = str(e)
                    project.save()
                    log_audit(request.user, project, 'deploy', False, request, str(e))
                
                return redirect('project_detail', project_id=project.id)
                
        except Exception as e:
            logger.error(f"Project creation error: {e}")
            messages.error(request, 'Failed to create project')
            return redirect('create_project')
    
    context = {
        'subscriptions': subscriptions,
    }
    return render(request, 'create_project.html', context)


@login_required(login_url='login')
def project_detail(request, project_id):
    """Project detail page"""
    project = get_object_or_404(HostedProject, id=project_id, user=request.user)
    
    # Update last accessed
    project.last_accessed = timezone.now()
    project.save(update_fields=['last_accessed'])
    
    # Check expiry
    project.check_and_update_expiry()
    
    # Get stats
    stats = project.get_resource_usage()
    
    # Get logs
    try:
        controller = ProjectControlService(project)
        logs = controller.get_logs(tail=50)
    except:
        logs = "Logs not available"
    
    subscriptions = Subscription.objects.all().order_by('plan_name', 'duration')
    
    context = {
        'project': project,
        'subscriptions': subscriptions,
        'stats': stats,
        'logs': logs,
    }
    
    return render(request, 'project_detail.html', context)


@login_required(login_url='login')
@require_POST
@csrf_protect
def sync_project(request, project_id):
    """Sync project from GitHub"""
    project = get_object_or_404(HostedProject, id=project_id, user=request.user)
    
    if project.is_expired():
        messages.error(request, 'Cannot sync expired project. Please renew subscription.')
        return redirect('project_detail', project_id=project.id)
    
    if project.is_manually_disabled:
        messages.error(request, 'Cannot sync disabled project. Please enable it first.')
        return redirect('project_detail', project_id=project.id)
    
    try:
        syncer = GitHubSyncService(project)
        success, message = syncer.sync_from_github()
        
        log_audit(request.user, project, 'sync', success, request, message)
        
        if success:
            messages.success(request, 'Project synced successfully!')
        else:
            messages.error(request, f'Sync failed: {message}')
            
    except Exception as e:
        logger.error(f"Sync error: {e}")
        messages.error(request, f'Sync error: {str(e)}')
        log_audit(request.user, project, 'sync', False, request, str(e))
    
    return redirect('project_detail', project_id=project.id)


@login_required(login_url='login')
@require_POST
@csrf_protect
def toggle_project(request, project_id):
    """Enable/Disable project"""
    project = get_object_or_404(HostedProject, id=project_id, user=request.user)
    
    try:
        controller = ProjectControlService(project)
        
        if not project.is_manually_disabled:
            # Disable
            success, message = controller.stop_project()
            project.is_manually_disabled = True
            project.status = 'disabled'
            action = 'stop'
            action_text = 'disabled'
        else:
            # Enable
            if project.is_expired():
                messages.error(request, 'Cannot enable expired project. Please renew subscription.')
                return redirect('project_detail', project_id=project.id)
            
            success, message = controller.start_project()
            project.is_manually_disabled = False
            if success:
                project.status = 'active'
            action = 'start'
            action_text = 'enabled'
        
        project.save()
        log_audit(request.user, project, action, success, request, message)
        
        if success:
            messages.success(request, f'Project {action_text} successfully!')
        else:
            messages.error(request, f'Failed to {action_text} project: {message}')
            
    except Exception as e:
        logger.error(f"Toggle error: {e}")
        messages.error(request, f'Error: {str(e)}')
        log_audit(request.user, project, 'toggle', False, request, str(e))
    
    return redirect('project_detail', project_id=project.id)


@login_required(login_url='login')
@require_POST
@csrf_protect
def restart_project(request, project_id):
    """Restart project"""
    project = get_object_or_404(HostedProject, id=project_id, user=request.user)
    
    if project.is_expired():
        messages.error(request, 'Cannot restart expired project. Please renew subscription.')
        return redirect('project_detail', project_id=project.id)
    
    if project.is_manually_disabled:
        messages.error(request, 'Cannot restart disabled project. Please enable it first.')
        return redirect('project_detail', project_id=project.id)
    
    try:
        controller = ProjectControlService(project)
        success, message = controller.restart_project()
        
        log_audit(request.user, project, 'restart', success, request, message)
        
        if success:
            messages.success(request, 'Project restarted successfully!')
        else:
            messages.error(request, f'Restart failed: {message}')
            
    except Exception as e:
        logger.error(f"Restart error: {e}")
        messages.error(request, f'Restart error: {str(e)}')
        log_audit(request.user, project, 'restart', False, request, str(e))
    
    return redirect('project_detail', project_id=project.id)


@login_required(login_url='login')
@require_POST
@csrf_protect
def update_project_subscription(request, project_id):
    """Update/renew subscription"""
    project = get_object_or_404(HostedProject, id=project_id, user=request.user)
    subscription_id = request.POST.get('subscription_plan')
    
    try:
        subscription = Subscription.objects.get(id=subscription_id)
        
        with transaction.atomic():
            project.subscription_plan = subscription
            
            # Calculate new expiry
            duration_days = subscription.get_duration_days()
            project.expires_at = timezone.now() + timedelta(days=duration_days)
            
            # Reactivate if expired
            if project.status == 'expired':
                project.status = 'active'
                # Try to restart container
                try:
                    controller = ProjectControlService(project)
                    controller.start_project()
                except:
                    pass
            
            project.save()
            
            log_audit(request.user, project, 'update_subscription', True, request,
                     f"Updated to {subscription}")
            
            messages.success(request, 
                           f'Subscription updated to {subscription}. '
                           f'Expires on {project.expires_at.strftime("%b %d, %Y")}')
            
    except Subscription.DoesNotExist:
        messages.error(request, 'Invalid subscription plan')
    except Exception as e:
        logger.error(f"Subscription update error: {e}")
        messages.error(request, 'Failed to update subscription')
    
    return redirect('project_detail', project_id=project.id)


@login_required(login_url='login')
@csrf_protect
def delete_project(request, project_id):
    """Delete project"""
    project = get_object_or_404(HostedProject, id=project_id, user=request.user)
    
    if request.method == 'POST':
        project_name = project.project_name
        
        try:
            # Stop container
            controller = ProjectControlService(project)
            controller.stop_project()
            
            # Remove files
            import shutil
            from pathlib import Path
            project_dir = Path('/var/www/deployed_projects') / str(project.id)
            
            if project_dir.exists():
                shutil.rmtree(project_dir)
            
            # Log before deletion
            log_audit(request.user, project, 'delete', True, request,
                     f"Deleted project {project_name}")
            
            # Delete from database
            project.delete()
            
            logger.info(f"Project deleted: {project_name} by {request.user.username}")
            messages.success(request, f'Project "{project_name}" deleted successfully')
            
        except Exception as e:
            logger.error(f"Delete error: {e}")
            messages.error(request, f'Failed to delete project: {str(e)}')
        
        return redirect('dashboard')
    
    return render(request, 'project_confirm_delete.html', {'project': project})







from .models import StaticWebsite
from .services.static_website_service import StaticWebsiteService
from datetime import timedelta



@login_required(login_url='login')
def static_websites_dashboard(request):
    """Dashboard for static websites"""
    if request.user.profile.status != 'authorized':
        return redirect('unknow')
    
    websites = StaticWebsite.objects.filter(user=request.user)
    
    # Check and update expiry status
    for website in websites:
        if website.check_and_update_expiry():
            messages.warning(
                request,
                f'Website "{website.project_name}" has expired.'
            )
    
    context = {
        'websites': websites,
    }
    
    return render(request, 'static_websites_dashboard.html', context)


@login_required(login_url='login')
@csrf_protect
def create_static_website(request):
    """Create new static website"""
    if request.user.profile.status != 'authorized':
        return redirect('unknow')
    
    if request.method == 'POST':
        # Get form data
        project_name = request.POST.get('project_name', '').strip()
        subdomain = request.POST.get('subdomain', '').strip().lower()
        source_type = request.POST.get('source_type')
        github_url = request.POST.get('github_url', '').strip()
        duration = request.POST.get('duration')
        
        # Client information
        client_name = request.POST.get('client_name', '').strip()
        client_address = request.POST.get('client_address', '').strip()
        client_phone = request.POST.get('client_phone', '').strip()
        client_email = request.POST.get('client_email', '').strip()
        
        # File upload
        zip_file = request.FILES.get('zip_file')
        
        # Validation
        if not project_name or not subdomain or not source_type or not duration:
            messages.error(request, 'Project name, subdomain, source type, and duration are required')
            return redirect('create_static_website')
        
        if not client_name or not client_address or not client_phone:
            messages.error(request, 'Client name, address, and phone are required')
            return redirect('create_static_website')
        
        if len(project_name) < 3:
            messages.error(request, 'Project name must be at least 3 characters')
            return redirect('create_static_website')
        
        if len(client_name) < 2:
            messages.error(request, 'Client name must be at least 2 characters')
            return redirect('create_static_website')
        
        if len(client_phone) < 7:
            messages.error(request, 'Please enter a valid phone number')
            return redirect('create_static_website')
        
        # Validate email if provided
        if client_email:
            email_regex = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
            if not re.match(email_regex, client_email):
                messages.error(request, 'Please enter a valid email address')
                return redirect('create_static_website')
        
        # Validate subdomain
        if not re.match(r'^[a-z0-9-]+$', subdomain):
            messages.error(request, 'Subdomain can only contain lowercase letters, numbers, and hyphens')
            return redirect('create_static_website')
        
        if len(subdomain) < 3:
            messages.error(request, 'Subdomain must be at least 3 characters')
            return redirect('create_static_website')
        
        # Check reserved subdomains
        reserved = ['www', 'api', 'admin', 'mail', 'ftp', 'blog', 'shop', 'store', 'app', 'static']
        if subdomain in reserved:
            messages.error(request, 'This subdomain is reserved')
            return redirect('create_static_website')
        
        # Check if subdomain exists in both models
        if (StaticWebsite.objects.filter(subdomain=subdomain).exists() or 
            HostedProject.objects.filter(subdomain=subdomain).exists()):
            messages.error(request, 'Subdomain already taken')
            return redirect('create_static_website')
        
        # Validate source
        if source_type == 'github':
            if not github_url:
                messages.error(request, 'GitHub URL is required')
                return redirect('create_static_website')
            if not github_url.startswith(('https://github.com/', 'http://github.com/')):
                messages.error(request, 'Please enter a valid GitHub repository URL')
                return redirect('create_static_website')
        elif source_type == 'zip':
            if not zip_file:
                messages.error(request, 'ZIP file is required')
                return redirect('create_static_website')
            if not zip_file.name.endswith('.zip'):
                messages.error(request, 'Please upload a ZIP file')
                return redirect('create_static_website')
            # Check file size (max 100MB)
            if zip_file.size > 100 * 1024 * 1024:
                messages.error(request, 'ZIP file must be less than 100MB')
                return redirect('create_static_website')
        else:
            messages.error(request, 'Invalid source type')
            return redirect('create_static_website')
        
        # Validate duration
        valid_durations = dict(StaticWebsite.DURATION_CHOICES).keys()
        if duration not in valid_durations:
            messages.error(request, 'Invalid duration selected')
            return redirect('create_static_website')
        
        try:
            with transaction.atomic():
                # Create static website
                website = StaticWebsite.objects.create(
                    user=request.user,
                    project_name=project_name,
                    subdomain=subdomain,
                    source_type=source_type,
                    github_url=github_url if source_type == 'github' else None,
                    zip_file=zip_file if source_type == 'zip' else None,
                    duration=duration,
                    expires_at=timezone.now() + timedelta(days=StaticWebsite().get_duration_days() if duration else 30),
                    client_name=client_name,
                    client_address=client_address,
                    client_phone=client_phone,
                    client_email=client_email if client_email else None,
                    status='pending'
                )
                
                # Calculate expiry date
                duration_days = website.get_duration_days()
                website.expires_at = timezone.now() + timedelta(days=duration_days)
                website.save()
                
                # Log audit
                log_audit(request.user, None, 'create', True, request,
                         f"Created static website: {project_name} for client {client_name}")
                
                # Deploy website
                try:
                    deployer = StaticWebsiteService(website)
                    success, message = deployer.deploy()
                    
                    if success:
                        messages.success(request, 'Static website deployed successfully!')
                        logger.info(f"Static website deployed: {website.subdomain} by {request.user.username}")
                    else:
                        messages.error(request, f'Deployment failed: {message}')
                        logger.error(f"Static website deployment failed: {message}")
                        
                except Exception as e:
                    logger.error(f"Deployment error: {e}", exc_info=True)
                    messages.error(request, f'Deployment error: {str(e)}')
                    website.status = 'failed'
                    website.deployment_log = str(e)
                    website.save()
                
                return redirect('static_website_detail', website_id=website.id)
                
        except Exception as e:
            logger.error(f"Static website creation error: {e}")
            messages.error(request, 'Failed to create static website')
            return redirect('create_static_website')
    
    context = {
        'duration_choices': StaticWebsite.DURATION_CHOICES,
    }
    return render(request, 'create_static_website.html', context)


@login_required(login_url='login')
def static_website_detail(request, website_id):
    """Static website detail page"""
    website = get_object_or_404(StaticWebsite, id=website_id, user=request.user)
    
    # Update last accessed
    website.last_accessed = timezone.now()
    website.save(update_fields=['last_accessed'])
    
    # Check expiry
    website.check_and_update_expiry()
    
    context = {
        'website': website,
        'duration_choices': StaticWebsite.DURATION_CHOICES,
    }
    
    return render(request, 'static_website_detail.html', context)


@login_required(login_url='login')
@require_POST
@csrf_protect
def toggle_static_website(request, website_id):
    """Enable/Disable static website"""
    website = get_object_or_404(StaticWebsite, id=website_id, user=request.user)
    
    try:
        service = StaticWebsiteService(website)
        
        if not website.is_manually_disabled:
            # Disable
            success, message = service.disable_website()
            website.is_manually_disabled = True
            website.status = 'disabled'
            action_text = 'disabled'
        else:
            # Enable
            if website.is_expired():
                messages.error(request, 'Cannot enable expired website. Please renew subscription.')
                return redirect('static_website_detail', website_id=website.id)
            
            success, message = service.enable_website()
            website.is_manually_disabled = False
            if success:
                website.status = 'active'
            action_text = 'enabled'
        
        website.save()
        
        if success:
            messages.success(request, f'Website {action_text} successfully!')
        else:
            messages.error(request, f'Failed to {action_text} website: {message}')
            
    except Exception as e:
        logger.error(f"Toggle error: {e}")
        messages.error(request, f'Error: {str(e)}')
    
    return redirect('static_website_detail', website_id=website.id)


@login_required(login_url='login')
@require_POST
@csrf_protect
def renew_static_website(request, website_id):
    """Renew static website subscription"""
    website = get_object_or_404(StaticWebsite, id=website_id, user=request.user)
    duration = request.POST.get('duration')
    
    # Validate duration
    valid_durations = dict(StaticWebsite.DURATION_CHOICES).keys()
    if duration not in valid_durations:
        messages.error(request, 'Invalid duration selected')
        return redirect('static_website_detail', website_id=website.id)
    
    try:
        with transaction.atomic():
            website.duration = duration
            
            # Calculate new expiry (add to current expiry if not expired, or from now if expired)
            duration_days = website.get_duration_days()
            
            if website.is_expired():
                website.expires_at = timezone.now() + timedelta(days=duration_days)
            else:
                website.expires_at = website.expires_at + timedelta(days=duration_days)
            
            # Reactivate if expired
            if website.status == 'expired':
                website.status = 'active'
                service = StaticWebsiteService(website)
                service.enable_website()
            
            website.save()
            
            log_audit(request.user, None, 'update', True, request,
                     f"Renewed static website {website.project_name} for {duration}")
            
            messages.success(request, 
                           f'Subscription renewed for {dict(StaticWebsite.DURATION_CHOICES)[duration]}. '
                           f'Expires on {website.expires_at.strftime("%b %d, %Y")}')
            
    except Exception as e:
        logger.error(f"Renewal error: {e}")
        messages.error(request, 'Failed to renew subscription')
    
    return redirect('static_website_detail', website_id=website.id)


@login_required(login_url='login')
@csrf_protect
def delete_static_website(request, website_id):
    """Delete static website"""
    website = get_object_or_404(StaticWebsite, id=website_id, user=request.user)
    
    if request.method == 'POST':
        website_name = website.project_name
        
        try:
            # Remove deployment and configuration
            service = StaticWebsiteService(website)
            service.delete_website()
            
            # Log before deletion
            log_audit(request.user, None, 'delete', True, request,
                     f"Deleted static website {website_name}")
            
            # Delete from database
            website.delete()
            
            logger.info(f"Static website deleted: {website_name} by {request.user.username}")
            messages.success(request, f'Static website "{website_name}" deleted successfully')
            
        except Exception as e:
            logger.error(f"Delete error: {e}")
            messages.error(request, f'Failed to delete website: {str(e)}')
        
        return redirect('static_websites_dashboard')
    
    return render(request, 'static_website_confirm_delete.html', {'website': website})


@login_required(login_url='login')
@require_POST
@csrf_protect
def redeploy_static_website(request, website_id):
    """Redeploy static website from source"""
    website = get_object_or_404(StaticWebsite, id=website_id, user=request.user)
    
    if website.is_expired():
        messages.error(request, 'Cannot redeploy expired website. Please renew subscription.')
        return redirect('static_website_detail', website_id=website.id)
    
    if website.is_manually_disabled:
        messages.error(request, 'Cannot redeploy disabled website. Please enable it first.')
        return redirect('static_website_detail', website_id=website.id)
    
    try:
        service = StaticWebsiteService(website)
        success, message = service.deploy()
        
        if success:
            messages.success(request, 'Website redeployed successfully!')
        else:
            messages.error(request, f'Redeployment failed: {message}')
            
    except Exception as e:
        logger.error(f"Redeploy error: {e}")
        messages.error(request, f'Redeployment error: {str(e)}')
    
    return redirect('static_website_detail', website_id=website.id)


def logout_view(request):
    """User logout"""
    logout(request)
    return redirect('login')

