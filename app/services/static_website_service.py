"""
Service for deploying static websites from GitHub or ZIP files
"""
import os
import shutil
import zipfile
import subprocess
import logging
from pathlib import Path
from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)


class StaticWebsiteService:
    """Handle deployment of static websites"""
    
    def __init__(self, static_website):
        self.website = static_website
        
        # Use different paths based on OS
        if os.name == 'nt':  # Windows
            # Use project directory for Windows development
            self.base_path = Path(settings.BASE_DIR) / 'deployed_websites'
        else:  # Linux/Unix (Docker/Production)
            self.base_path = Path('/var/www/static_websites')
            
        self.deploy_path = self.base_path / str(self.website.id)
        
    def deploy(self):
        """Main deployment method"""
        try:
            self.website.status = 'processing'
            self.website.save()
            
            # Clean up any existing deployment
            self._cleanup_deployment()
            
            # Create deployment directory
            self.deploy_path.mkdir(parents=True, exist_ok=True)
            
            # Deploy based on source type
            if self.website.source_type == 'github':
                success, message = self._deploy_from_github()
            else:
                success, message = self._deploy_from_zip()
            
            if success:
                # Post-deployment setup
                self._setup_nginx_config()
                self._reload_nginx()
                
                self.website.status = 'active'
                self.website.deployed_at = timezone.now()
                self.website.deploy_path = str(self.deploy_path)
                self.website.deployment_log = message
                self.website.save()
                
                logger.info(f"Static website deployed successfully: {self.website.subdomain}")
                return True, "Website deployed successfully!"
            else:
                self.website.status = 'failed'
                self.website.deployment_log = message
                self.website.save()
                logger.error(f"Deployment failed for {self.website.subdomain}: {message}")
                return False, message
                
        except Exception as e:
            error_msg = f"Deployment error: {str(e)}"
            self.website.status = 'failed'
            self.website.deployment_log = error_msg
            self.website.save()
            logger.error(error_msg, exc_info=True)
            return False, error_msg
    
    def _cleanup_deployment(self):
        """Clean up existing deployment files"""
        try:
            if self.deploy_path.exists():
                logger.info(f"Cleaning up existing deployment at {self.deploy_path}")
                shutil.rmtree(self.deploy_path, ignore_errors=True)
            
            # Recreate the directory
            self.deploy_path.mkdir(parents=True, exist_ok=True)
            
        except Exception as e:
            logger.warning(f"Cleanup warning: {str(e)}")
    
    def _deploy_from_github(self):
        """Deploy static website from GitHub repository"""
        repo_path = self.deploy_path / 'repo'
        
        try:
            # Remove existing repo if present
            if repo_path.exists():
                logger.info(f"Removing existing repo at {repo_path}")
                shutil.rmtree(repo_path)
                
            # Ensure parent directory exists
            repo_path.parent.mkdir(parents=True, exist_ok=True)
            
            # Clone repository
            clone_cmd = [
                'git', 'clone',
                '--depth', '1',
                '--single-branch',
                self.website.github_url,
                str(repo_path)
            ]
            
            logger.info(f"Cloning repository: {self.website.github_url}")
            result = subprocess.run(
                clone_cmd,
                capture_output=True,
                text=True,
                timeout=300
            )
            
            if result.returncode != 0:
                return False, f"Git clone failed: {result.stderr}"
            
            # Check if it's a React/Node project
            package_json = repo_path / 'package.json'
            
            if package_json.exists():
                logger.info("Detected Node.js project, building...")
                # Build React/Node project
                success, message = self._build_node_project(repo_path)
                if not success:
                    return False, message
            else:
                logger.info("Detected static HTML project, copying files...")
                # Direct HTML/CSS/JS - move files to public directory
                public_path = self.deploy_path / 'public'
                public_path.mkdir(exist_ok=True)
                
                # Copy all files except .git
                for item in repo_path.iterdir():
                    if item.name != '.git':
                        dest_path = public_path / item.name
                        if item.is_dir():
                            if dest_path.exists():
                                shutil.rmtree(dest_path)
                            shutil.copytree(item, dest_path)
                        else:
                            shutil.copy2(item, dest_path)
            
            return True, "Successfully deployed from GitHub"
            
        except subprocess.TimeoutExpired:
            return False, "Git clone timeout - repository too large or network issue"
        except PermissionError as e:
            return False, f"Permission denied: {str(e)}. Check Docker volume permissions."
        except Exception as e:
            logger.error(f"GitHub deployment error: {str(e)}", exc_info=True)
            return False, f"GitHub deployment error: {str(e)}"
        finally:
            # Cleanup repo folder if it still exists
            if repo_path.exists():
                try:
                    shutil.rmtree(repo_path, ignore_errors=True)
                    logger.info("Cleaned up temporary repo directory")
                except Exception as e:
                    logger.warning(f"Could not cleanup repo directory: {e}")
    
    def _deploy_from_zip(self):
        """Deploy static website from ZIP file"""
        extract_path = self.deploy_path / 'extracted'
        
        try:
            if not self.website.zip_file:
                return False, "No ZIP file provided"
            
            # Remove existing extraction if present
            if extract_path.exists():
                shutil.rmtree(extract_path)
            
            zip_path = self.website.zip_file.path
            extract_path.mkdir(exist_ok=True)
            
            # Extract ZIP file
            logger.info(f"Extracting ZIP file: {zip_path}")
            with zipfile.ZipFile(zip_path, 'r') as zip_ref:
                zip_ref.extractall(extract_path)
            
            # Check if it's a React/Node project
            package_json = extract_path / 'package.json'
            
            if package_json.exists():
                logger.info("Detected Node.js project in ZIP, building...")
                # Build React/Node project
                success, message = self._build_node_project(extract_path)
                if not success:
                    return False, message
            else:
                logger.info("Detected static HTML project in ZIP, copying files...")
                # Direct HTML/CSS/JS - move to public directory
                public_path = self.deploy_path / 'public'
                
                # Remove existing public directory
                if public_path.exists():
                    shutil.rmtree(public_path)
                
                public_path.mkdir(exist_ok=True)
                
                # Check if files are in a subdirectory
                items = list(extract_path.iterdir())
                if len(items) == 1 and items[0].is_dir():
                    # Files are in a single subdirectory
                    source_dir = items[0]
                else:
                    # Files are at root level
                    source_dir = extract_path
                
                # Copy all files
                for item in source_dir.iterdir():
                    dest_path = public_path / item.name
                    if item.is_dir():
                        if dest_path.exists():
                            shutil.rmtree(dest_path)
                        shutil.copytree(item, dest_path)
                    else:
                        shutil.copy2(item, dest_path)
            
            return True, "Successfully deployed from ZIP file"
            
        except zipfile.BadZipFile:
            return False, "Invalid ZIP file"
        except PermissionError as e:
            return False, f"Permission denied: {str(e)}. Check file permissions."
        except Exception as e:
            logger.error(f"ZIP deployment error: {str(e)}", exc_info=True)
            return False, f"ZIP deployment error: {str(e)}"
        finally:
            # Cleanup extracted folder
            if extract_path.exists():
                try:
                    shutil.rmtree(extract_path, ignore_errors=True)
                    logger.info("Cleaned up temporary extraction directory")
                except Exception as e:
                    logger.warning(f"Could not cleanup extraction directory: {e}")
    
    def _build_node_project(self, project_path):
        """Build React/Node.js project"""
        try:
            logger.info("Installing npm dependencies...")
            # Install dependencies
            npm_install = subprocess.run(
                ['npm', 'install'],
                cwd=project_path,
                capture_output=True,
                text=True,
                timeout=600
            )
            
            if npm_install.returncode != 0:
                return False, f"npm install failed: {npm_install.stderr}"
            
            logger.info("Building project...")
            # Build project
            npm_build = subprocess.run(
                ['npm', 'run', 'build'],
                cwd=project_path,
                capture_output=True,
                text=True,
                timeout=600
            )
            
            if npm_build.returncode != 0:
                return False, f"npm build failed: {npm_build.stderr}"
            
            # Find build output directory
            build_dirs = ['build', 'dist', 'out', 'public']
            build_path = None
            
            for dir_name in build_dirs:
                potential_path = project_path / dir_name
                if potential_path.exists() and potential_path.is_dir():
                    # Check if it contains files (not empty)
                    if list(potential_path.iterdir()):
                        build_path = potential_path
                        logger.info(f"Found build directory: {dir_name}")
                        break
            
            if not build_path:
                return False, "Could not find build output directory (build/dist/out/public)"
            
            # Move build files to public directory
            public_path = self.deploy_path / 'public'
            
            # Remove existing public directory
            if public_path.exists():
                shutil.rmtree(public_path)
            
            # Move or copy build files
            shutil.move(str(build_path), str(public_path))
            logger.info(f"Moved build files to {public_path}")
            
            return True, "Project built successfully"
            
        except subprocess.TimeoutExpired:
            return False, "Build timeout - process took too long (>10 minutes)"
        except PermissionError as e:
            return False, f"Permission error during build: {str(e)}"
        except Exception as e:
            logger.error(f"Build error: {str(e)}", exc_info=True)
            return False, f"Build error: {str(e)}"
    
    def _setup_nginx_config(self):
        """Setup Nginx configuration for static website"""
        # Use POSIX path format for nginx config
        public_path_posix = str(self.deploy_path / 'public').replace('\\', '/')
        
        config_content = f"""
server {{
    listen 80;
    server_name {self.website.subdomain}.samitchaudhary.com.np;
    
    root {public_path_posix};
    index index.html index.htm;
    
    # Security headers
    add_header X-Frame-Options "SAMEORIGIN" always;
    add_header X-Content-Type-Options "nosniff" always;
    add_header X-XSS-Protection "1; mode=block" always;
    
    # Single Page Application support
    location / {{
        try_files $uri $uri/ /index.html;
    }}
    
    # Cache static assets
    location ~* \\.(jpg|jpeg|png|gif|ico|css|js|svg|woff|woff2|ttf|eot)$ {{
        expires 1y;
        add_header Cache-Control "public, immutable";
    }}
    
    # Deny access to hidden files
    location ~ /\\. {{
        deny all;
    }}
    
    # Custom error pages
    error_page 404 /index.html;
    error_page 500 502 503 504 /50x.html;
    
    # Gzip compression
    gzip on;
    gzip_vary on;
    gzip_min_length 1024;
    gzip_types text/plain text/css text/xml text/javascript application/x-javascript application/xml+rss application/javascript application/json;
}}
"""
        
        try:
            # For Windows development, store config in project directory
            if os.name == 'nt':  # Windows
                nginx_config_dir = Path(settings.BASE_DIR) / 'nginx_configs'
                nginx_config_dir.mkdir(exist_ok=True)
                config_path = nginx_config_dir / f'static_{self.website.subdomain}.conf'
                enabled_path = config_path  # No symlinks on Windows dev
                
                config_path.write_text(config_content)
                logger.info(f"Created Nginx config (Windows): {config_path}")
                logger.info("Note: Manual Nginx configuration required on Windows")
            else:  # Linux/Unix (Docker/Production)
                config_path = Path(f'/etc/nginx/sites-available/static_{self.website.subdomain}')
                enabled_path = Path(f'/etc/nginx/sites-enabled/static_{self.website.subdomain}')
                
                # Ensure directories exist
                config_path.parent.mkdir(parents=True, exist_ok=True)
                enabled_path.parent.mkdir(parents=True, exist_ok=True)
                
                config_path.write_text(config_content)
                logger.info(f"Created Nginx config: {config_path}")
                
                # Create symlink
                if enabled_path.exists():
                    enabled_path.unlink()
                enabled_path.symlink_to(config_path)
                logger.info(f"Enabled Nginx config: {enabled_path}")
            
        except Exception as e:
            logger.error(f"Failed to setup Nginx config: {e}")
            # Don't raise on Windows - config is informational only
            if os.name != 'nt':
                raise
    
    def _reload_nginx(self):
        """Reload Nginx configuration"""
        # Skip on Windows development
        if os.name == 'nt':
            logger.info("Skipping Nginx reload on Windows - manual configuration required")
            return
            
        try:
            # Test configuration first
            logger.info("Testing Nginx configuration...")
            test_cmd = subprocess.run(
                ['nginx', '-t'],
                capture_output=True,
                text=True
            )
            
            if test_cmd.returncode == 0:
                # Reload Nginx
                logger.info("Reloading Nginx...")
                subprocess.run(['systemctl', 'reload', 'nginx'], check=True)
                logger.info("Nginx reloaded successfully")
            else:
                logger.error(f"Nginx config test failed: {test_cmd.stderr}")
                raise Exception(f"Nginx configuration test failed: {test_cmd.stderr}")
                
        except FileNotFoundError:
            # Nginx or systemctl not found, might be in Docker
            logger.warning("Could not reload Nginx - nginx/systemctl not found")
        except Exception as e:
            logger.error(f"Failed to reload Nginx: {e}")
            # Don't raise - deployment can continue
    
    def disable_website(self):
        """Disable the static website"""
        try:
            if os.name == 'nt':  # Windows
                logger.info("Website disable on Windows - manual Nginx configuration required")
                self.website.status = 'disabled'
                self.website.save()
                return True, "Website marked as disabled (manual Nginx config required)"
            
            config_path = Path(f'/etc/nginx/sites-enabled/static_{self.website.subdomain}')
            if config_path.exists():
                config_path.unlink()
                logger.info(f"Disabled website: {self.website.subdomain}")
            
            self._reload_nginx()
            
            self.website.status = 'disabled'
            self.website.save()
            
            return True, "Website disabled successfully"
        except Exception as e:
            logger.error(f"Failed to disable website: {e}")
            return False, f"Failed to disable: {str(e)}"
    
    def enable_website(self):
        """Enable the static website"""
        try:
            if os.name == 'nt':  # Windows
                logger.info("Website enable on Windows - manual Nginx configuration required")
                self.website.status = 'active'
                self.website.save()
                return True, "Website marked as active (manual Nginx config required)"
            
            config_available = Path(f'/etc/nginx/sites-available/static_{self.website.subdomain}')
            config_enabled = Path(f'/etc/nginx/sites-enabled/static_{self.website.subdomain}')
            
            if not config_enabled.exists() and config_available.exists():
                config_enabled.symlink_to(config_available)
                logger.info(f"Enabled website: {self.website.subdomain}")
            
            self._reload_nginx()
            
            self.website.status = 'active'
            self.website.save()
            
            return True, "Website enabled successfully"
        except Exception as e:
            logger.error(f"Failed to enable website: {e}")
            return False, f"Failed to enable: {str(e)}"
    
    def delete_website(self):
        """Delete website files and configuration"""
        try:
            if os.name == 'nt':  # Windows
                # Remove config file
                nginx_config_dir = Path(settings.BASE_DIR) / 'nginx_configs'
                config_file = nginx_config_dir / f'static_{self.website.subdomain}.conf'
                if config_file.exists():
                    config_file.unlink()
                    logger.info(f"Removed config file: {config_file}")
            else:  # Linux/Unix
                # Remove Nginx config
                config_available = Path(f'/etc/nginx/sites-available/static_{self.website.subdomain}')
                config_enabled = Path(f'/etc/nginx/sites-enabled/static_{self.website.subdomain}')
                
                if config_enabled.exists():
                    config_enabled.unlink()
                    logger.info(f"Removed enabled config: {config_enabled}")
                
                if config_available.exists():
                    config_available.unlink()
                    logger.info(f"Removed available config: {config_available}")
                
                self._reload_nginx()
            
            # Remove deployment files
            if self.deploy_path.exists():
                shutil.rmtree(self.deploy_path)
                logger.info(f"Removed deployment files: {self.deploy_path}")
            
            return True, "Website deleted successfully"
        except Exception as e:
            logger.error(f"Failed to delete website: {e}")
            return False, f"Failed to delete: {str(e)}"
    
    def redeploy(self):
        """Redeploy the website (useful for updates)"""
        logger.info(f"Redeploying website: {self.website.subdomain}")
        return self.deploy()