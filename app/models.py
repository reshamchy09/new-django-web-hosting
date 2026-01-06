from django.db import models
from django.contrib.auth.models import User
from django.utils import timezone
import uuid


class Profile(models.Model):
    STATUS_CHOICES = (
        ('authorized', 'Authorized'),
        ('unauthorized', 'Unauthorized'),
    )

    user = models.OneToOneField(User, on_delete=models.CASCADE)
    phone = models.CharField(max_length=15, blank=True)
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='unauthorized'
    )
    max_projects = models.IntegerField(default=5)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.user.username
    
    def can_create_project(self):
        """Check if user can create more projects"""
        current_projects = HostedProject.objects.filter(user=self.user).count()
        return current_projects < self.max_projects


class Subscription(models.Model):
    """Subscription plans available for projects"""
    DURATION_CHOICES = [
        ('3days', '3 Days Trial'),
        ('1month', '1 Month'),
        ('3months', '3 Months'),
        ('6months', '6 Months'),
        ('9months', '9 Months'),
        ('1year', '1 Year'),
        ('2years', '2 Years'),
        ('3years', '3 Years'),
        ('4years', '4 Years'),
        ('5years', '5 Years'),
    ]
    
    PLAN_CHOICES = [
        ('free', 'Free'),
        ('basic', 'Basic'),
        ('pro', 'Pro'),
        ('enterprise', 'Enterprise'),
    ]
    
    plan_name = models.CharField(max_length=20, choices=PLAN_CHOICES)
    duration = models.CharField(max_length=20, choices=DURATION_CHOICES)
    price = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    features = models.TextField(help_text="Comma-separated features")
    
    class Meta:
        unique_together = ['plan_name', 'duration']
    
    def __str__(self):
        return f"{self.get_plan_name_display()} - {self.get_duration_display()}"
    
    def get_duration_days(self):
        """Convert duration to days"""
        duration_map = {
            '3days': 3,
            '1month': 30,
            '3months': 90,
            '6months': 180,
            '9months': 270,
            '1year': 365,
            '2years': 730,
            '3years': 1095,
            '4years': 1460,
            '5years': 1825,
        }
        return duration_map.get(self.duration, 0)
    
    @property
    def features_list(self):
        """Return features as a list"""
        if self.features:
            return [f.strip() for f in self.features.split(',')]
        return []


class HostedProject(models.Model):
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('deploying', 'Deploying'),
        ('active', 'Active'),
        ('failed', 'Failed'),
        ('stopped', 'Stopped'),
        ('disabled', 'Disabled'),
        ('expired', 'Expired'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='projects')
    project_name = models.CharField(max_length=100)
    subdomain = models.CharField(max_length=100, unique=True)
    github_url = models.URLField()
    subscription_plan = models.ForeignKey(Subscription, on_delete=models.SET_NULL, null=True, blank=True)

     # Client Information
    client_name = models.CharField(max_length=200, null=True, blank=True)
    client_address = models.TextField(null=True, blank=True)
    client_phone = models.CharField(max_length=20, null=True, blank=True)
    client_email = models.EmailField(blank=True, null=True)
    
    # Project duration management
    expires_at = models.DateTimeField(null=True, blank=True)
    auto_renew = models.BooleanField(default=False)
    
    # Technical details
    port = models.IntegerField(unique=True, null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    deployment_log = models.TextField(blank=True)
    is_manually_disabled = models.BooleanField(default=False)
    
    # GitHub sync tracking
    last_synced_at = models.DateTimeField(null=True, blank=True)
    last_commit_hash = models.CharField(max_length=40, blank=True)
    auto_sync = models.BooleanField(default=False)
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    deployed_at = models.DateTimeField(null=True, blank=True)
    last_accessed = models.DateTimeField(null=True, blank=True)
    
    class Meta:
        ordering = ['-created_at']
    
    def __str__(self):
        return f"{self.subdomain} - {self.user.username}"
    
    @property
    def full_url(self):
        if self.port:
            return f"http://{self.subdomain}.localhost:{self.port}"
        return f"http://{self.subdomain}.samitchaudhary.com.np"
    
    def is_expired(self):
        """Check if project subscription is expired"""
        if not self.expires_at:
            return False
        return timezone.now() > self.expires_at
    
    @property
    def can_access(self):
        """Check if project can be accessed"""
        # Check if manually disabled by admin
        if self.is_manually_disabled:
            return False
        
        # Check if expired
        if self.is_expired():
            return False
        
        # Check if status is active
        return self.status == 'active'
    
    @property
    def is_enabled(self):
        """For backward compatibility - project is enabled if not manually disabled and not expired"""
        return not self.is_manually_disabled and not self.is_expired()
    
    def check_and_update_expiry(self):
        """Check expiry and update status if needed"""
        if self.is_expired() and self.status != 'expired':
            self.status = 'expired'
            self.save()
            return True
        return False
    
    def get_resource_usage(self):
        """Get resource usage stats"""
        # Placeholder - implement actual resource monitoring later
        return {
            'cpu': 0,
            'memory': 0,
            'disk': 0,
            'bandwidth': 0,
        }


class AuditLog(models.Model):
    ACTION_CHOICES = [
        ('create', 'Create'),
        ('update', 'Update'),
        ('delete', 'Delete'),
        ('deploy', 'Deploy'),
        ('sync', 'Sync'),
        ('start', 'Start'),
        ('stop', 'Stop'),
        ('restart', 'Restart'),
        ('toggle', 'Toggle'),
        ('update_subscription', 'Update Subscription'),
    ]
    
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    project = models.ForeignKey(HostedProject, on_delete=models.CASCADE, null=True, blank=True)
    action = models.CharField(max_length=50, choices=ACTION_CHOICES)
    success = models.BooleanField(default=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=500, blank=True)
    details = models.TextField(blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        ordering = ['-timestamp']
        
    def __str__(self):
        return f"{self.user} - {self.action} - {self.timestamp}"
    







class StaticWebsite(models.Model):
    """Model for hosting static websites (HTML/CSS/JS/React)"""
    
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('processing', 'Processing'),
        ('active', 'Active'),
        ('failed', 'Failed'),
        ('disabled', 'Disabled'),
        ('expired', 'Expired'),
    ]
    
    SOURCE_CHOICES = [
        ('github', 'GitHub Repository'),
        ('zip', 'ZIP File Upload'),
    ]
    
    DURATION_CHOICES = [
        ('3days', '3 Days Trial'),
        ('1month', '1 Month'),
        ('3months', '3 Months'),
        ('6months', '6 Months'),
        ('1year', '1 Year'),
        ('2years', '2 Years'),
        ('3years', '3 Years'),
    ]
    
    # Primary fields
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='static_websites')
    
    # Project details
    project_name = models.CharField(max_length=100)
    subdomain = models.CharField(max_length=100, unique=True)
    
    # Client information
    client_name = models.CharField(max_length=200)
    client_address = models.TextField()
    client_phone = models.CharField(max_length=20)
    client_email = models.EmailField(blank=True, null=True)
    
    # Source information
    source_type = models.CharField(max_length=10, choices=SOURCE_CHOICES)
    github_url = models.URLField(blank=True, null=True, help_text="GitHub repository URL")
    zip_file = models.FileField(upload_to='static_websites/uploads/', blank=True, null=True)
    
    # Duration management
    duration = models.CharField(max_length=20, choices=DURATION_CHOICES)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    
    # Status and deployment
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    deployment_log = models.TextField(blank=True)
    is_manually_disabled = models.BooleanField(default=False)
    
    # File system path
    deploy_path = models.CharField(max_length=500, blank=True)
    
    # Timestamps
    updated_at = models.DateTimeField(auto_now=True)
    deployed_at = models.DateTimeField(null=True, blank=True)
    last_accessed = models.DateTimeField(null=True, blank=True)
    
    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Static Website'
        verbose_name_plural = 'Static Websites'
    
    def __str__(self):
        return f"{self.project_name} ({self.subdomain}) - {self.client_name}"
    
    @property
    def full_url(self):
        """Get the full URL of the static website"""
        return f"https://{self.subdomain}.samitchaudhary.com.np"
    
    def get_duration_days(self):
        """Convert duration to days"""
        duration_map = {
            '3days': 3,
            '1month': 30,
            '3months': 90,
            '6months': 180,
            '1year': 365,
            '2years': 730,
            '3years': 1095,
        }
        return duration_map.get(self.duration, 30)
    
    def is_expired(self):
        """Check if website subscription is expired"""
        if not self.expires_at:
            return False
        return timezone.now() > self.expires_at
    
    @property
    def can_access(self):
        """Check if website can be accessed"""
        if self.is_manually_disabled:
            return False
        if self.is_expired():
            return False
        return self.status == 'active'
    
    def check_and_update_expiry(self):
        """Check expiry and update status if needed"""
        if self.is_expired() and self.status != 'expired':
            self.status = 'expired'
            self.save()
            return True
        return False
    
    @property
    def source_display(self):
        """Display source information"""
        if self.source_type == 'github':
            return f"GitHub: {self.github_url}"
        else:
            return f"ZIP Upload: {self.zip_file.name if self.zip_file else 'N/A'}"
    
    @property
    def days_remaining(self):
        """Calculate days remaining until expiration"""
        if not self.expires_at:
            return None
        delta = self.expires_at - timezone.now()
        return max(0, delta.days)