
from django.core.management.base import BaseCommand
from app.models import HostedProject, ProjectMetrics
from app.services.project_control_service import ProjectControlService
from django.utils import timezone
import logging

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Monitor and log resource usage for all active projects'

    def handle(self, *args, **options):
        active_projects = HostedProject.objects.filter(status='active')
        
        self.stdout.write(f'Monitoring {active_projects.count()} active projects...')
        
        for project in active_projects:
            try:
                controller = ProjectControlService(project)
                stats = controller.get_stats()
                
                if stats:
                    # Save metrics to database
                    ProjectMetrics.objects.create(
                        project=project,
                        cpu_percent=stats['cpu_percent'],
                        memory_mb=stats['memory_usage_mb'],
                        is_healthy=True
                    )
                    
                    # Check for resource limits
                    if stats['cpu_percent'] > 80:
                        self.stdout.write(
                            self.style.WARNING(
                                f'⚠ High CPU: {project.project_name} at {stats["cpu_percent"]}%'
                            )
                        )
                        logger.warning(
                            f'High CPU usage for project {project.id}: {stats["cpu_percent"]}%'
                        )
                    
                    if stats['memory_percent'] > 90:
                        self.stdout.write(
                            self.style.WARNING(
                                f'⚠ High Memory: {project.project_name} at {stats["memory_percent"]}%'
                            )
                        )
                        logger.warning(
                            f'High memory usage for project {project.id}: {stats["memory_percent"]}%'
                        )
                    
                    self.stdout.write(
                        f'✓ {project.project_name}: CPU {stats["cpu_percent"]}%, '
                        f'RAM {stats["memory_usage_mb"]}MB'
                    )
                else:
                    # Mark as unhealthy
                    ProjectMetrics.objects.create(
                        project=project,
                        cpu_percent=0,
                        memory_mb=0,
                        is_healthy=False
                    )
                    self.stdout.write(
                        self.style.ERROR(f'✗ {project.project_name}: No stats available')
                    )
                    
            except Exception as e:
                self.stdout.write(
                    self.style.ERROR(f'✗ Error monitoring {project.project_name}: {str(e)}')
                )
                logger.error(f'Error monitoring project {project.id}: {e}')
        
        self.stdout.write(self.style.SUCCESS('Monitoring complete'))

