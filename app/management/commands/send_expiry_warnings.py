
from django.core.management.base import BaseCommand
from django.core.mail import send_mail
from django.utils import timezone
from django.conf import settings
from datetime import timedelta
from app.models import HostedProject
import logging

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Send expiry warnings to users'

    def add_arguments(self, parser):
        parser.add_argument(
            '--days',
            type=int,
            default=3,
            help='Days before expiry to send warning',
        )

    def handle(self, *args, **options):
        days = options['days']
        cutoff = timezone.now() + timedelta(days=days)
        
        # Find projects expiring soon
        expiring_projects = HostedProject.objects.filter(
            expires_at__lte=cutoff,
            expires_at__gte=timezone.now(),
            status='active'
        ).select_related('user')
        
        count = expiring_projects.count()
        self.stdout.write(f'Found {count} projects expiring in {days} days')
        
        for project in expiring_projects:
            days_left = (project.expires_at - timezone.now()).days
            
            try:
                subject = f'Project {project.project_name} expires in {days_left} days'
                message = f"""
Hello {project.user.username},

Your project "{project.project_name}" will expire in {days_left} days.

Project: {project.project_name}
Subdomain: {project.subdomain}
Expires: {project.expires_at.strftime('%B %d, %Y')}

Please renew your subscription to keep your project running.

Visit: https://yourdomain.com/projects/{project.id}/

Best regards,
The Hosting Team
"""
                
                send_mail(
                    subject,
                    message,
                    settings.DEFAULT_FROM_EMAIL,
                    [project.user.email],
                    fail_silently=False,
                )
                
                self.stdout.write(
                    self.style.SUCCESS(f'✓ Sent warning to {project.user.email}')
                )
                logger.info(f'Sent expiry warning for project {project.id}')
                
            except Exception as e:
                self.stdout.write(
                    self.style.ERROR(f'✗ Failed to send email for {project.project_name}: {str(e)}')
                )
                logger.error(f'Failed to send expiry warning for project {project.id}: {e}')
        
        self.stdout.write(self.style.SUCCESS('Email sending complete'))