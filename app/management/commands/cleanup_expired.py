
from django.core.management.base import BaseCommand
from django.utils import timezone
from app.models import HostedProject
from app.services.project_control_service import ProjectControlService
import logging

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Stop containers for expired projects'

    def add_arguments(self, parser):
        parser.add_argument(
            '--force',
            action='store_true',
            help='Force stop all expired projects',
        )
        parser.add_argument(
            '--grace-days',
            type=int,
            default=0,
            help='Grace period in days before stopping',
        )

    def handle(self, *args, **options):
        force = options['force']
        grace_days = options['grace_days']
        
        self.stdout.write(self.style.WARNING('Checking for expired projects...'))
        
        # Find expired projects
        expired_projects = HostedProject.objects.filter(
            expires_at__lt=timezone.now(),
            status__in=['active', 'disabled']
        )
        
        if grace_days > 0:
            cutoff = timezone.now() - timezone.timedelta(days=grace_days)
            expired_projects = expired_projects.filter(expires_at__lt=cutoff)
        
        count = expired_projects.count()
        
        if count == 0:
            self.stdout.write(self.style.SUCCESS('No expired projects found'))
            return
        
        self.stdout.write(f'Found {count} expired projects')
        
        for project in expired_projects:
            try:
                days_expired = (timezone.now() - project.expires_at).days
                self.stdout.write(
                    f'Processing: {project.project_name} (expired {days_expired} days ago)'
                )
                
                if not force:
                    confirm = input(f'Stop {project.project_name}? [y/N]: ')
                    if confirm.lower() != 'y':
                        continue
                
                # Stop container
                controller = ProjectControlService(project)
                success, message = controller.stop_project()
                
                if success:
                    project.status = 'expired'
                    project.save()
                    self.stdout.write(
                        self.style.SUCCESS(f'✓ Stopped {project.project_name}')
                    )
                    logger.info(f'Stopped expired project: {project.id}')
                else:
                    self.stdout.write(
                        self.style.ERROR(f'✗ Failed to stop {project.project_name}: {message}')
                    )
                    logger.error(f'Failed to stop expired project {project.id}: {message}')
                    
            except Exception as e:
                self.stdout.write(
                    self.style.ERROR(f'✗ Error processing {project.project_name}: {str(e)}')
                )
                logger.error(f'Error stopping expired project {project.id}: {e}')
        
        self.stdout.write(self.style.SUCCESS('Cleanup complete'))