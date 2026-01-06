import os
import sys
import docker
import subprocess
import time
import hashlib
import secrets
import shutil
from pathlib import Path
from django.conf import settings
from django.core.cache import cache
import logging

logger = logging.getLogger(__name__)


class DeploymentService:
    """
    Secure deployment service using Docker containers
    """
    
    # Use appropriate base directory based on OS
    if sys.platform == 'win32':
        BASE_DEPLOY_DIR = Path('C:/deployed_projects')
    else:
        BASE_DEPLOY_DIR = Path('/var/www/deployed_projects')
    
    PORT_RANGE_START = 8000
    PORT_RANGE_END = 9000
    MAX_DEPLOYMENT_TIME = 600  # 10 minutes
    
    # Resource limits per container
    RESOURCE_LIMITS = {
        'mem_limit': '512m',
        'memswap_limit': '512m',
        'cpu_quota': 50000,  # 50% of one CPU core
        'cpu_period': 100000,
        'pids_limit': 50,
        'storage_limit': '2G',
    }
    
    def __init__(self, project):
        self.project = project
        self.project_dir = self.BASE_DEPLOY_DIR / str(self.project.id)
        self.container_name = f"project_{self.project.id}"
        
        try:
            self.docker_client = docker.from_env()
        except Exception as e:
            logger.error(f"Docker connection failed: {e}")
            raise Exception("Docker is not available. Please ensure Docker is running.")
    
    def rate_limit_check(self):
        """Check deployment rate limit"""
        key = f'deploy_limit_{self.project.user.id}'
        count = cache.get(key, 0)
        
        if count >= 5:  # Max 5 deployments per hour
            return False, "Rate limit exceeded. Please wait before deploying again."
        
        cache.set(key, count + 1, 3600)  # 1 hour
        return True, "Rate limit OK"
    
    def validate_github_url(self):
        """Validate GitHub URL"""
        import re
        
        # Only allow GitHub repositories
        patterns = [
            r'^https://github\.com/[\w-]+/[\w.-]+\.git$',
            r'^https://github\.com/[\w-]+/[\w.-]+$',
        ]
        
        url = self.project.github_url.strip()
        
        for pattern in patterns:
            if re.match(pattern, url):
                return True, "GitHub URL validated"
        
        return False, "Invalid GitHub URL. Only github.com repositories are allowed."
    
    def clone_repository(self):
        """Clone GitHub repository with timeout"""
        try:
            # Clean up existing directory - FIXED for Windows
            if self.project_dir.exists():
                logger.info(f"Removing existing directory: {self.project_dir}")
                try:
                    shutil.rmtree(self.project_dir, ignore_errors=True)
                    time.sleep(1)  # Wait a bit for Windows to release locks
                except Exception as e:
                    logger.warning(f"Error removing directory: {e}")
                    # Force remove on Windows
                    if sys.platform == 'win32':
                        try:
                            os.system(f'rmdir /S /Q "{self.project_dir}"')
                            time.sleep(1)
                        except:
                            pass
            
            # Create parent directory
            self.project_dir.parent.mkdir(parents=True, exist_ok=True)
            
            # Normalize URL
            url = self.project.github_url.strip()
            if not url.endswith('.git'):
                url += '.git'
            
            # Clone command
            cmd = ['git', 'clone', '--depth', '1', url, str(self.project_dir)]
            
            logger.info(f"Cloning: {cmd}")
            
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=300
            )
            
            if result.returncode != 0:
                error_msg = result.stderr or result.stdout
                logger.error(f"Git clone failed: {error_msg}")
                raise Exception(f"Git clone failed: {error_msg}")
            
            return True, "Repository cloned successfully"
            
        except subprocess.TimeoutExpired:
            return False, "Clone timeout - repository too large or slow connection"
        except Exception as e:
            logger.error(f"Clone error: {e}")
            return False, f"Clone error: {str(e)}"
    
    def find_django_settings(self):
        """Find Django project structure"""
        try:
            # Look for manage.py
            manage_py = self.project_dir / 'manage.py'
            if not manage_py.exists():
                return None, None, "manage.py not found"
            
            # Parse manage.py to find settings module
            content = manage_py.read_text()
            
            import re
            match = re.search(r'["\'](\w+)\.settings["\']', content)
            if match:
                project_name = match.group(1)
                return project_name, f'{project_name}.wsgi:application', "Django project detected"
            
            # Alternative: search for settings.py
            settings_files = list(self.project_dir.rglob('settings.py'))
            if settings_files:
                settings_dir = settings_files[0].parent
                project_name = settings_dir.name
                return project_name, f'{project_name}.wsgi:application', f"Found project: {project_name}"
            
            return None, None, "Could not detect Django project structure"
            
        except Exception as e:
            return None, None, f"Error detecting project: {str(e)}"
    
    def validate_requirements(self):
        """Validate and sanitize requirements.txt"""
        try:
            requirements_file = self.project_dir / 'requirements.txt'
            
            if not requirements_file.exists():
                return False, "requirements.txt not found"
            
            # Read requirements
            content = requirements_file.read_text()
            lines = [line.strip() for line in content.split('\n') if line.strip()]
            
            # Parse and validate packages
            validated_packages = []
            suspicious_packages = []
            
            for line in lines:
                if line.startswith('#'):
                    continue
                
                # Parse package name
                package_name = line.split('==')[0].split('>=')[0].split('<=')[0].split('>')[0].split('<')[0].strip()
                package_lower = package_name.lower().replace('_', '-')
                
                # Check against whitelist (basic check)
                if any(allowed in package_lower for allowed in ['django', 'rest', 'psycopg', 'pillow', 'celery', 'redis', 'request', 'gunicorn', 'white', 'cors', 'jwt', 'filter', 'yasg', 'environ', 'pytest']):
                    validated_packages.append(line)
                else:
                    # Log suspicious package but allow (you can make this stricter)
                    suspicious_packages.append(package_name)
                    validated_packages.append(line)
            
            if suspicious_packages:
                logger.warning(f"Suspicious packages in project {self.project.id}: {suspicious_packages}")
            
            # Limit number of packages
            if len(validated_packages) > 50:
                return False, "Too many dependencies (max 50 packages)"
            
            return True, f"Validated {len(validated_packages)} packages"
            
        except Exception as e:
            return False, f"Requirements validation error: {str(e)}"
    
    def scan_dependencies(self):
        """Scan for known vulnerabilities using safety"""
        requirements_file = self.project_dir / 'requirements.txt'
        
        try:
            result = subprocess.run(
                ['safety', 'check', '--json', '--file', str(requirements_file)],
                capture_output=True,
                text=True,
                timeout=60
            )
            
            if result.returncode != 0:
                # Parse safety output
                import json
                try:
                    vulnerabilities = json.loads(result.stdout)
                    if vulnerabilities:
                        vuln_summary = f"Found {len(vulnerabilities)} vulnerabilities"
                        logger.warning(f"Project {self.project.id}: {vuln_summary}")
                        return False, vuln_summary
                except:
                    pass
            
            return True, "No known vulnerabilities detected"
            
        except FileNotFoundError:
            logger.warning("Safety package not installed")
            return True, "Vulnerability scan skipped (safety not installed)"
        except Exception as e:
            logger.warning(f"Vulnerability scan error: {e}")
            return True, f"Scan warning: {str(e)}"
    
    def create_secure_dockerfile(self, project_name, wsgi_module):
        """Create production-ready Dockerfile"""
        
        # Create Python-based entrypoint script (more reliable than bash on Windows)
        entrypoint_script = f"""#!/usr/bin/env python3
import os
import sys
import subprocess

def run_command(cmd, description):
    print(f"{{description}}...")
    try:
        result = subprocess.run(cmd, shell=True, check=False, 
                              capture_output=True, text=True)
        if result.returncode == 0:
            print(f"[OK] {{description}} completed")
        else:
            print(f"[WARN] {{description}} failed: {{result.stderr}}")
            print("Continuing anyway...")
    except Exception as e:
        print(f"[WARN] {{description}} error: {{e}}")
        print("Continuing anyway...")

# Run migrations
run_command("python manage.py migrate --noinput", "Database migrations")

# Collect static files
run_command("python manage.py collectstatic --noinput --clear", "Static files collection")

# Start Gunicorn
print("Starting Gunicorn...")
os.execvp("gunicorn", [
    "gunicorn",
    "--bind", "0.0.0.0:8000",
    "--workers", "2",
    "--threads", "2",
    "--timeout", "60",
    "--max-requests", "1000",
    "--max-requests-jitter", "50",
    "--access-logfile", "/app/logs/access.log",
    "--error-logfile", "/app/logs/error.log",
    "--log-level", "info",
    "{wsgi_module}"
])
"""
        
        dockerfile_content = f"""FROM python:3.11-slim

# Install system dependencies
RUN apt-get update && apt-get install -y \\
    gcc \\
    postgresql-client \\
    && rm -rf /var/lib/apt/lists/*

# Security: Create non-root user
RUN groupadd -r appuser && useradd -r -g appuser -u 1000 appuser

# Set working directory
WORKDIR /app

# Copy requirements first (layer caching)
COPY requirements.txt .

# Install Python dependencies
RUN pip install --no-cache-dir --upgrade pip && \\
    pip install --no-cache-dir -r requirements.txt && \\
    pip install --no-cache-dir gunicorn whitenoise

# Copy application code
COPY --chown=appuser:appuser . .

# Create necessary directories
RUN mkdir -p /app/staticfiles /app/media /app/logs && \\
    chown -R appuser:appuser /app

# Copy and setup entrypoint
COPY --chown=appuser:appuser docker-entrypoint.py /app/docker-entrypoint.py
RUN chmod +x /app/docker-entrypoint.py

# Switch to non-root user
USER appuser

# Expose port
EXPOSE 8000

# Health check
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \\
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000').read()" || exit 1

# Use entrypoint script
ENTRYPOINT ["python3", "/app/docker-entrypoint.py"]
"""
        
        # Create Dockerfile
        dockerfile = self.project_dir / 'Dockerfile'
        dockerfile.write_text(dockerfile_content, encoding='utf-8')
        
        # Create Python entrypoint script
        entrypoint_file = self.project_dir / 'docker-entrypoint.py'
        entrypoint_file.write_text(entrypoint_script, encoding='utf-8')
        
        # Create .dockerignore
        dockerignore_content = """# Python
*.pyc
*.pyo
*.pyd
__pycache__/
*.so
*.egg
*.egg-info/
dist/
build/
*.log

# Django
*.sqlite3
db.sqlite3
/media/
/staticfiles/
.env
.env.*

# Git
.git/
.gitignore

# IDE
.vscode/
.idea/
*.swp
*.swo

# OS
.DS_Store
Thumbs.db

# Testing
.pytest_cache/
.coverage
htmlcov/

# Virtual environments
venv/
env/
ENV/
"""
        (self.project_dir / '.dockerignore').write_text(dockerignore_content, encoding='utf-8')
        
        # Create production settings override
        settings_override = f"""# Production settings override
import os

DEBUG = False

ALLOWED_HOSTS = ['{self.project.subdomain}.samitchaudhary.com.np', 'localhost', '127.0.0.1']

# Security settings
SECRET_KEY = os.environ.get('SECRET_KEY', '{secrets.token_urlsafe(50)}')
SECURE_SSL_REDIRECT = False  # Handled by Nginx
SESSION_COOKIE_SECURE = False  # Handled by Nginx
CSRF_COOKIE_SECURE = False  # Handled by Nginx
SECURE_BROWSER_XSS_FILTER = True
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = 'DENY'

# Static files
STATIC_ROOT = '/app/staticfiles'
STATIC_URL = '/static/'
STATICFILES_STORAGE = 'whitenoise.storage.CompressedManifestStaticFilesStorage'

# Media files
MEDIA_ROOT = '/app/media'
MEDIA_URL = '/media/'

# Database (use SQLite for simplicity, upgrade to PostgreSQL for production)
DATABASES = {{
    'default': {{
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': '/app/db.sqlite3',
    }}
}}

# Logging
LOGGING = {{
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {{
        'file': {{
            'level': 'ERROR',
            'class': 'logging.FileHandler',
            'filename': '/app/logs/django.log',
        }},
    }},
    'loggers': {{
        'django': {{
            'handlers': ['file'],
            'level': 'ERROR',
            'propagate': True,
        }},
    }},
}}
"""
        
        settings_file = self.project_dir / project_name / 'production_settings.py'
        try:
            settings_file.write_text(settings_override, encoding='utf-8')
        except:
            pass  # Settings file creation is optional
        
        return True, "Dockerfile created"
    
    def build_docker_image(self):
        """Build Docker image with proper error handling"""
        try:
            logger.info(f"Building image for project {self.project.id}")
            
            # Build with BuildKit for better caching
            image, build_logs = self.docker_client.images.build(
                path=str(self.project_dir),
                tag=f"hosted_project_{self.project.id}:latest",
                rm=True,
                forcerm=True,
                pull=False,
                nocache=False,
                buildargs={
                    'BUILDKIT_INLINE_CACHE': '1'
                }
            )
            
            # Log build output
            build_output = []
            for log in build_logs:
                if 'stream' in log:
                    build_output.append(log['stream'].strip())
            
            logger.info(f"Image built successfully: {image.id[:12]}")
            return True, f"Image built: {image.id[:12]}"
            
        except docker.errors.BuildError as e:
            error_msg = str(e)
            logger.error(f"Build error for project {self.project.id}: {error_msg}")
            return False, f"Build failed: {error_msg[:500]}"
        except Exception as e:
            logger.error(f"Unexpected build error: {e}")
            return False, f"Build error: {str(e)}"
    
    def stop_container(self):
        """Stop and remove existing container"""
        try:
            container = self.docker_client.containers.get(self.container_name)
            logger.info(f"Stopping container {self.container_name}")
            container.stop(timeout=10)
            container.remove(force=True)
            time.sleep(2)
            return True, "Container stopped"
        except docker.errors.NotFound:
            return True, "No container to stop"
        except Exception as e:
            logger.warning(f"Error stopping container: {e}")
            return True, f"Stop warning: {str(e)}"
    
    def get_available_port(self):
        """Find an available port"""
        from ..models import HostedProject
        import socket
        
        used_ports = set(
            HostedProject.objects.exclude(port__isnull=True)
            .values_list('port', flat=True)
        )
        
        for port in range(self.PORT_RANGE_START, self.PORT_RANGE_END):
            if port not in used_ports:
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                    if s.connect_ex(('127.0.0.1', port)) != 0:
                        return port
        
        raise Exception("No available ports in range")
    
    def create_docker_network(self):
        """Create isolated Docker network"""
        try:
            network = self.docker_client.networks.get('hosted_projects')
        except docker.errors.NotFound:
            network = self.docker_client.networks.create(
                'hosted_projects',
                driver='bridge',
                options={
                    'com.docker.network.bridge.name': 'hosted_br0',
                },
                enable_ipv6=False,
            )
            logger.info("Created Docker network: hosted_projects")
        
        return network
    
    def start_container(self):
        """Start Docker container with security restrictions"""
        try:
            # Stop existing
            self.stop_container()
            
            # Get port
            port = self.get_available_port()
            self.project.port = port
            self.project.save()
            
            # Create network
            network = self.create_docker_network()
            
            # Generate secret key
            secret_key = secrets.token_urlsafe(50)
            
            # Container configuration
            container = self.docker_client.containers.run(
                f"hosted_project_{self.project.id}:latest",
                name=self.container_name,
                detach=True,
                
                # Resource limits
                mem_limit=self.RESOURCE_LIMITS['mem_limit'],
                memswap_limit=self.RESOURCE_LIMITS['memswap_limit'],
                cpu_quota=self.RESOURCE_LIMITS['cpu_quota'],
                cpu_period=self.RESOURCE_LIMITS['cpu_period'],
                pids_limit=self.RESOURCE_LIMITS['pids_limit'],
                
                # Network
                network='hosted_projects',
                ports={'8000/tcp': ('127.0.0.1', port)},
                hostname=self.container_name,
                
                # Security (adjusted for Windows)
                read_only=False,
                cap_drop=['ALL'] if sys.platform != 'win32' else [],
                cap_add=['NET_BIND_SERVICE', 'CHOWN', 'SETUID', 'SETGID'] if sys.platform != 'win32' else [],
                security_opt=[
                    'no-new-privileges:true',
                ] if sys.platform != 'win32' else [],
                
                # Logging
                log_config=docker.types.LogConfig(
                    type='json-file',
                    config={
                        'max-size': '10m',
                        'max-file': '3',
                    }
                ),
                
                # Restart policy
                restart_policy={'Name': 'unless-stopped'},
                
                # Environment
                environment={
                    'PYTHONUNBUFFERED': '1',
                    'SECRET_KEY': secret_key,
                    'PORT': '8000',
                },
                
                # Labels
                labels={
                    'project_id': str(self.project.id),
                    'user_id': str(self.project.user.id),
                    'subdomain': self.project.subdomain,
                },
            )
            
            logger.info(f"Container {self.container_name} started on port {port}")
            
            # Wait for container to be healthy with better logging
            max_wait = 60  # Increased to 60 seconds
            for i in range(max_wait):
                time.sleep(2)  # Check every 2 seconds instead of 1
                container.reload()
                
                # Log progress every 10 seconds
                if i % 5 == 0:
                    logger.info(f"Waiting for container... ({i*2}s elapsed, status: {container.status})")
                
                if container.status == 'running':
                    # Check if port is responding
                    import socket
                    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                        s.settimeout(2)
                        if s.connect_ex(('127.0.0.1', port)) == 0:
                            logger.info(f"Container is responding on port {port}")
                            return True, f"Container started successfully on port {port}"
                
                if container.status == 'exited':
                    logs = container.logs().decode('utf-8')[-2000:]
                    logger.error(f"Container exited. Logs:\n{logs}")
                    return False, f"Container exited. Logs:\n{logs}"
            
            # Timeout - but get logs anyway
            logs = container.logs().decode('utf-8')[-2000:]
            logger.warning(f"Container timeout. Status: {container.status}. Logs:\n{logs}")
            return False, f"Container started but not responding after {max_wait*2}s. Check logs for details.\n\nRecent logs:\n{logs}"
            
        except Exception as e:
            logger.error(f"Failed to start container: {e}")
            return False, f"Start error: {str(e)}"
    
    def deploy(self):
        """Main deployment orchestration"""
        logs = []
        start_time = time.time()
        
        try:
            # Rate limit check
            success, message = self.rate_limit_check()
            logs.append(f"[{'OK' if success else 'FAIL'}] {message}")
            if not success:
                return False, '\n'.join(logs)
            
            # Validate GitHub URL
            self.project.status = 'validating'
            self.project.save()
            
            success, message = self.validate_github_url()
            logs.append(f"[{'OK' if success else 'FAIL'}] {message}")
            if not success:
                self.project.status = 'failed'
                self.project.deployment_log = '\n'.join(logs)
                self.project.save()
                return False, '\n'.join(logs)
            
            # Clone repository
            self.project.status = 'cloning'
            self.project.save()
            
            success, message = self.clone_repository()
            logs.append(f"[{'OK' if success else 'FAIL'}] {message}")
            if not success:
                self.project.status = 'failed'
                self.project.deployment_log = '\n'.join(logs)
                self.project.save()
                return False, '\n'.join(logs)
            
            # Find Django settings
            project_name, wsgi_module, message = self.find_django_settings()
            logs.append(f"[{'OK' if project_name else 'FAIL'}] {message}")
            if not project_name:
                self.project.status = 'failed'
                self.project.deployment_log = '\n'.join(logs)
                self.project.save()
                return False, '\n'.join(logs)
            
            # Validate requirements
            success, message = self.validate_requirements()
            logs.append(f"[{'OK' if success else 'FAIL'}] {message}")
            if not success:
                self.project.status = 'failed'
                self.project.deployment_log = '\n'.join(logs)
                self.project.save()
                return False, '\n'.join(logs)
            
            # Scan dependencies
            success, message = self.scan_dependencies()
            logs.append(f"[{'OK' if success else 'WARN'}] {message}")
            
            # Create Dockerfile
            success, message = self.create_secure_dockerfile(project_name, wsgi_module)
            logs.append(f"[{'OK' if success else 'FAIL'}] {message}")
            if not success:
                self.project.status = 'failed'
                self.project.deployment_log = '\n'.join(logs)
                self.project.save()
                return False, '\n'.join(logs)
            
            # Build Docker image
            self.project.status = 'building'
            self.project.save()
            
            success, message = self.build_docker_image()
            logs.append(f"[{'OK' if success else 'FAIL'}] {message}")
            if not success:
                self.project.status = 'failed'
                self.project.deployment_log = '\n'.join(logs)
                self.project.save()
                return False, '\n'.join(logs)
            
            # Start container
            self.project.status = 'starting'
            self.project.save()
            
            success, message = self.start_container()
            logs.append(f"[{'OK' if success else 'FAIL'}] {message}")
            
            if success:
                self.project.status = 'active'
                from django.utils import timezone
                self.project.deployed_at = timezone.now()
                
                elapsed = int(time.time() - start_time)
                logs.append(f"[OK] Deployment completed in {elapsed}s")
                logs.append(f"[OK] Access at: http://localhost:{self.project.port}")
            else:
                self.project.status = 'failed'
            
            self.project.deployment_log = '\n'.join(logs)
            self.project.save()
            
            return success, '\n'.join(logs)
            
        except Exception as e:
            logger.error(f"Deployment error: {e}", exc_info=True)
            logs.append(f"[FAIL] Unexpected error: {str(e)}")
            self.project.status = 'failed'
            self.project.deployment_log = '\n'.join(logs)
            self.project.save()
            return False, '\n'.join(logs)