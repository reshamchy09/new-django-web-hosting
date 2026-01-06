import subprocess
import os
import shutil
from pathlib import Path
from django.conf import settings
from django.utils import timezone


class GitHubSyncService:
    """Service to sync project from GitHub repository"""
    
    def __init__(self, project):
        self.project = project
        # Use the same base directory logic as DeploymentService
        import sys
        if sys.platform == 'win32':
            base_dir = Path('C:/deployed_projects')
        else:
            base_dir = Path('/var/www/deployed_projects')
        
        self.project_dir = base_dir / str(self.project.id)
    
    def is_git_repo(self):
        """Check if directory is a git repository"""
        git_dir = self.project_dir / '.git'
        return git_dir.exists() and git_dir.is_dir()
    
    def get_latest_commit_hash(self):
        """Get the latest commit hash from the repository"""
        if not self.is_git_repo():
            return None
            
        try:
            result = subprocess.run(
                ['git', 'rev-parse', 'HEAD'],
                cwd=str(self.project_dir),
                capture_output=True,
                text=True,
                timeout=30
            )
            
            if result.returncode == 0:
                return result.stdout.strip()
            return None
        except Exception as e:
            return None
    
    def get_remote_commit_hash(self, branch='main'):
        """Get the latest commit hash from remote GitHub"""
        try:
            # Extract owner and repo from GitHub URL
            import re
            url = self.project.github_url.strip()
            
            # Parse GitHub URL
            match = re.search(r'github\.com[/:]([^/]+)/([^/.]+)', url)
            if not match:
                return None
            
            owner, repo = match.groups()
            repo = repo.replace('.git', '')
            
            # Use git ls-remote to get remote commit without cloning
            result = subprocess.run(
                ['git', 'ls-remote', f'https://github.com/{owner}/{repo}.git', f'refs/heads/{branch}'],
                capture_output=True,
                text=True,
                timeout=30
            )
            
            if result.returncode == 0 and result.stdout:
                return result.stdout.split()[0]
            
            # Try master if main fails
            if branch == 'main':
                return self.get_remote_commit_hash('master')
            
            return None
        except Exception as e:
            return None
    
    def get_current_branch(self):
        """Detect the default branch from GitHub or local repo"""
        try:
            # If we have a local git repo, check current branch
            if self.is_git_repo():
                result = subprocess.run(
                    ['git', 'rev-parse', '--abbrev-ref', 'HEAD'],
                    cwd=str(self.project_dir),
                    capture_output=True,
                    text=True,
                    timeout=30
                )
                
                if result.returncode == 0:
                    branch = result.stdout.strip()
                    if branch != 'HEAD':
                        return branch
            
            # Otherwise, check remote GitHub
            import re
            url = self.project.github_url.strip()
            
            match = re.search(r'github\.com[/:]([^/]+)/([^/.]+)', url)
            if not match:
                return 'main'
            
            owner, repo = match.groups()
            repo = repo.replace('.git', '')
            
            # Check which branch exists on remote
            for branch in ['main', 'master']:
                result = subprocess.run(
                    ['git', 'ls-remote', '--heads', f'https://github.com/{owner}/{repo}.git', branch],
                    capture_output=True,
                    text=True,
                    timeout=30
                )
                if result.returncode == 0 and result.stdout:
                    return branch
            
            return 'main'
            
        except Exception as e:
            return 'main'
    
    def check_for_updates(self):
        """Check if there are updates available from GitHub"""
        try:
            # Get current branch
            branch = self.get_current_branch()
            
            # Get local commit (if exists)
            local_commit = self.project.last_commit_hash or self.get_latest_commit_hash()
            
            # Get remote commit from GitHub
            remote_commit = self.get_remote_commit_hash(branch)
            
            if not remote_commit:
                return True, "Could not check remote, will attempt sync"
            
            if not local_commit:
                return True, "No local commit record, will sync"
            
            # Compare commits
            if local_commit != remote_commit:
                return True, f"Updates available (local: {local_commit[:8]}, remote: {remote_commit[:8]})"
            
            return False, f"Already up to date (commit: {local_commit[:8]})"
            
        except Exception as e:
            return True, f"Check failed, will attempt sync: {str(e)}"
    
    def clone_repository(self):
        """Clone fresh copy from GitHub"""
        try:
            # Remove existing directory
            if self.project_dir.exists():
                try:
                    shutil.rmtree(self.project_dir, ignore_errors=True)
                    import time
                    time.sleep(1)
                except Exception as e:
                    # Force remove on Windows
                    import sys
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
            
            # Clone repository
            result = subprocess.run(
                ['git', 'clone', url, str(self.project_dir)],
                capture_output=True,
                text=True,
                timeout=300
            )
            
            if result.returncode != 0:
                error_msg = result.stderr or result.stdout
                return False, f"Clone failed: {error_msg}"
            
            return True, "Repository cloned successfully"
            
        except subprocess.TimeoutExpired:
            return False, "Clone timeout - repository too large or slow connection"
        except Exception as e:
            return False, f"Clone error: {str(e)}"
    
    def pull_latest_changes(self):
        """Pull latest changes if git repo exists, otherwise re-clone"""
        try:
            # Check if directory exists and is a git repo
            if not self.project_dir.exists() or not self.is_git_repo():
                # No git repo - do fresh clone
                return self.clone_repository()
            
            # Try to pull changes
            branch = self.get_current_branch()
            
            # Fetch all latest changes
            result = subprocess.run(
                ['git', 'fetch', 'origin', branch],
                cwd=str(self.project_dir),
                capture_output=True,
                text=True,
                timeout=60
            )
            
            if result.returncode != 0:
                # Fetch failed - re-clone
                return self.clone_repository()
            
            # Clean any local changes
            subprocess.run(
                ['git', 'clean', '-fd'],
                cwd=str(self.project_dir),
                capture_output=True,
                text=True,
                timeout=30
            )
            
            # Hard reset to remote branch
            result = subprocess.run(
                ['git', 'reset', '--hard', f'origin/{branch}'],
                cwd=str(self.project_dir),
                capture_output=True,
                text=True,
                timeout=60
            )
            
            if result.returncode != 0:
                # Reset failed - re-clone
                return self.clone_repository()
            
            return True, f"Successfully pulled from origin/{branch}"
            
        except Exception as e:
            # Any error - re-clone
            return self.clone_repository()
    
    def rebuild_docker_image(self):
        """Rebuild Docker image with new code"""
        try:
            import docker
            import logging
            
            logger = logging.getLogger(__name__)
            client = docker.from_env()
            
            # Find Django settings
            from .deployment_service import DeploymentService
            deployer = DeploymentService(self.project)
            
            logger.info(f"Project directory: {self.project_dir}")
            logger.info(f"Directory exists: {self.project_dir.exists()}")
            
            if self.project_dir.exists():
                logger.info(f"Directory contents: {list(self.project_dir.iterdir())[:10]}")
            
            logger.info("Finding Django settings...")
            project_name, wsgi_module, message = deployer.find_django_settings()
            
            if not project_name:
                return False, f"Could not detect Django project structure: {message}"
            
            logger.info(f"Detected Django project: {project_name}, WSGI: {wsgi_module}")
            
            # Recreate Dockerfile and supporting files
            logger.info("Creating Dockerfile and supporting files...")
            success, msg = deployer.create_secure_dockerfile(project_name, wsgi_module)
            if not success:
                return False, f"Failed to create Dockerfile: {msg}"
            
            # Verify Dockerfile exists
            dockerfile_path = self.project_dir / 'Dockerfile'
            entrypoint_path = self.project_dir / 'docker-entrypoint.py'
            dockerignore_path = self.project_dir / '.dockerignore'
            
            logger.info(f"Dockerfile exists: {dockerfile_path.exists()}")
            logger.info(f"Entrypoint exists: {entrypoint_path.exists()}")
            logger.info(f"Dockerignore exists: {dockerignore_path.exists()}")
            
            if not dockerfile_path.exists():
                return False, "Dockerfile was not created successfully"
            
            # Build new image with detailed logging
            logger.info("Building Docker image...")
            image, build_logs = client.images.build(
                path=str(self.project_dir),
                tag=f"hosted_project_{self.project.id}:latest",
                rm=True,
                forcerm=True,
                pull=False,
                nocache=True,
                dockerfile='Dockerfile'  # Explicitly specify Dockerfile name
            )
            
            # Log build output
            build_output = []
            for log in build_logs:
                if 'stream' in log:
                    build_output.append(log['stream'].strip())
                    logger.debug(log['stream'].strip())
            
            logger.info(f"Image built successfully: {image.id[:12]}")
            return True, f"Image rebuilt: {image.id[:12]}"
            
        except docker.errors.BuildError as e:
            error_msg = str(e)
            logger.error(f"Build error: {error_msg}")
            
            # Try to get more details
            if hasattr(e, 'build_log'):
                for entry in e.build_log:
                    if 'stream' in entry:
                        logger.error(entry['stream'])
            
            return False, f"Build failed: {error_msg[:500]}"
        except docker.errors.APIError as e:
            logger.error(f"Docker API error: {e}")
            return False, f"Docker error: {str(e)}"
        except Exception as e:
            import traceback
            tb = traceback.format_exc()
            logger.error(f"Rebuild error: {e}\n{tb}")
            return False, f"Rebuild failed: {str(e)}"
    
    def restart_container(self):
        """Restart the Docker container"""
        try:
            from .project_control_service import ProjectControlService
            controller = ProjectControlService(self.project)
            
            # Stop existing container
            controller.stop_project()
            
            import time
            time.sleep(2)
            
            # Start new container
            success, message = controller.start_project()
            
            return success, message
            
        except Exception as e:
            return False, f"Restart failed: {str(e)}"
    
    def get_commit_difference(self, old_commit, new_commit):
        """Get the list of changes between commits"""
        try:
            if not self.is_git_repo():
                return []
            
            if not old_commit or not new_commit or old_commit == new_commit:
                return []
            
            result = subprocess.run(
                ['git', 'log', '--oneline', f'{old_commit}..{new_commit}'],
                cwd=str(self.project_dir),
                capture_output=True,
                text=True,
                timeout=30
            )
            
            if result.returncode == 0:
                commits = [line for line in result.stdout.split('\n') if line.strip()]
                return commits[:10]
            
            return []
        except Exception as e:
            return []
    
    def sync_from_github(self):
        """Main sync method - pulls latest code and rebuilds Docker container"""
        logs = []
        
        try:
            # Check if project directory exists
            if not self.project_dir.exists():
                logs.append("⚠️  Project directory not found, will create fresh clone")
            
            # Store old commit hash
            old_commit = self.project.last_commit_hash or self.get_latest_commit_hash()
            logs.append(f"📍 Current commit: {old_commit[:8] if old_commit else 'unknown'}")
            
            # Get current branch
            branch = self.get_current_branch()
            logs.append(f"🌿 Branch: {branch}")
            
            # Check for updates
            has_updates, message = self.check_for_updates()
            logs.append(f"🔍 Update check: {message}")
            
            # Pull/clone latest code
            logs.append(f"\n⬇️  Fetching latest code from GitHub...")
            success, message = self.pull_latest_changes()
            logs.append(f"{'✅' if success else '❌'} Sync: {message}")
            
            if not success:
                self.project.deployment_log += f"\n\n{'='*60}\n"
                self.project.deployment_log += f"❌ Failed Sync at {timezone.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
                self.project.deployment_log += f"{'='*60}\n"
                self.project.deployment_log += '\n'.join(logs)
                self.project.save()
                return False, '\n'.join(logs)
            
            # Get new commit hash
            new_commit = self.get_latest_commit_hash()
            if new_commit:
                logs.append(f"📍 New commit: {new_commit[:8]}")
                
                # Show commit differences
                if old_commit and old_commit != new_commit:
                    commit_changes = self.get_commit_difference(old_commit, new_commit)
                    if commit_changes:
                        logs.append(f"\n📝 Changes ({len(commit_changes)} commit(s)):")
                        for change in commit_changes:
                            logs.append(f"   • {change}")
            
            # Rebuild Docker image
            logs.append(f"\n🔨 Rebuilding Docker image...")
            success, message = self.rebuild_docker_image()
            logs.append(f"{'✅' if success else '❌'} Build: {message}")
            
            if not success:
                self.project.deployment_log += f"\n\n{'='*60}\n"
                self.project.deployment_log += f"❌ Failed Build at {timezone.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
                self.project.deployment_log += f"{'='*60}\n"
                self.project.deployment_log += '\n'.join(logs)
                self.project.save()
                return False, '\n'.join(logs)
            
            # Restart container with new image
            logs.append(f"\n🔄 Restarting container...")
            success, message = self.restart_container()
            logs.append(f"{'✅' if success else '⚠️ '} Restart: {message}")
            
            # Update project record
            self.project.last_synced_at = timezone.now()
            if new_commit:
                self.project.last_commit_hash = new_commit
            
            # Save deployment log
            sync_log = f"\n\n{'='*60}\n"
            sync_log += f"🔄 GitHub Sync at {timezone.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
            sync_log += f"{'='*60}\n"
            sync_log += '\n'.join(logs)
            sync_log += f"\n{'='*60}\n"
            
            if success:
                sync_log += "✅ Sync completed successfully!\n"
            else:
                sync_log += "⚠️  Sync completed with warnings\n"
            
            sync_log += f"{'='*60}\n"
            
            self.project.deployment_log += sync_log
            self.project.save()
            
            return True, '\n'.join(logs)
            
        except Exception as e:
            logs.append(f"\n❌ Unexpected error: {str(e)}")
            
            self.project.deployment_log += f"\n\n{'='*60}\n"
            self.project.deployment_log += f"❌ Sync Error at {timezone.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
            self.project.deployment_log += f"{'='*60}\n"
            self.project.deployment_log += '\n'.join(logs)
            self.project.save()
            
            return False, '\n'.join(logs)