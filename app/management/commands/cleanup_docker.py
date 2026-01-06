
from django.core.management.base import BaseCommand
import docker
import logging

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Clean up unused Docker images and containers'

    def add_arguments(self, parser):
        parser.add_argument(
            '--images',
            action='store_true',
            help='Remove unused images',
        )
        parser.add_argument(
            '--containers',
            action='store_true',
            help='Remove stopped containers',
        )
        parser.add_argument(
            '--all',
            action='store_true',
            help='Clean up everything',
        )

    def handle(self, *args, **options):
        try:
            client = docker.from_env()
            
            if options['all'] or options['containers']:
                self.stdout.write('Removing stopped containers...')
                removed = client.containers.prune()
                self.stdout.write(
                    self.style.SUCCESS(
                        f'✓ Removed {len(removed["ContainersDeleted"] or [])} containers'
                    )
                )
            
            if options['all'] or options['images']:
                self.stdout.write('Removing unused images...')
                removed = client.images.prune(filters={'dangling': False})
                space_freed = removed['SpaceReclaimed'] / (1024 * 1024)  # MB
                self.stdout.write(
                    self.style.SUCCESS(
                        f'✓ Removed unused images, freed {space_freed:.2f}MB'
                    )
                )
            
            # Show disk usage
            df = client.df()
            self.stdout.write('\nDocker Disk Usage:')
            for key in ['Images', 'Containers', 'Volumes']:
                data = df.get(key, [])
                if isinstance(data, list):
                    count = len(data)
                    self.stdout.write(f'  {key}: {count}')
            
            self.stdout.write(self.style.SUCCESS('\nCleanup complete'))
            
        except Exception as e:
            self.stdout.write(self.style.ERROR(f'Error: {str(e)}'))
            logger.error(f'Docker cleanup error: {e}')
