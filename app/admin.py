from django.contrib import admin
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.utils import timezone
from .models import Profile, Subscription, HostedProject,StaticWebsite


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = (
        'user',
        'get_email',
        'phone',
        'status',
        'created_at'
    )

    search_fields = (
        'user__username',
        'user__email',
        'phone'
    )

    list_filter = (
        'status',
        'created_at'
    )

    list_editable = ('status',)

    actions = ['make_authorized', 'make_unauthorized']

    def get_email(self, obj):
        return obj.user.email
    get_email.short_description = 'Email'

    # ✅ Admin Action: Authorize selected users
    def make_authorized(self, request, queryset):
        queryset.update(status='authorized')
        self.message_user(request, "Selected users have been AUTHORIZED successfully.")
    make_authorized.short_description = "Authorize selected users"

    # ❌ Admin Action: Unauthorize selected users
    def make_unauthorized(self, request, queryset):
        queryset.update(status='unauthorized')
        self.message_user(request, "Selected users have been UNAUTHORIZED successfully.")
    make_unauthorized.short_description = "Unauthorize selected users"


@admin.register(Subscription)
class SubscriptionAdmin(admin.ModelAdmin):
    list_display = ['plan_name', 'duration', 'price', 'get_duration_days', 'get_features']
    list_filter = ['plan_name', 'duration']
    search_fields = ['plan_name', 'features']
    ordering = ['plan_name', 'duration']
    
    fieldsets = (
        ('Plan Details', {
            'fields': ('plan_name', 'duration', 'price')
        }),
        ('Features', {
            'fields': ('features',),
            'description': 'Enter comma-separated features'
        }),
    )
    
    def get_duration_days(self, obj):
        return f"{obj.get_duration_days()} days"
    get_duration_days.short_description = 'Duration (Days)'
    
    def get_features(self, obj):
        features = obj.features_list
        if features:
            feature_text = ', '.join(features[:3])
            if len(features) > 3:
                feature_text += '...'
            return feature_text
        return '-'
    get_features.short_description = 'Features'


@admin.register(HostedProject)
class HostedProjectAdmin(admin.ModelAdmin):
    list_display = [
        'project_name',
        'get_client_info',
        'user', 
        'subdomain', 
        'get_status_badge',
        'get_access_status',
        'port', 
        'get_expiry_status',
        'created_at'
    ]
    list_filter = [
        'status', 
        'is_manually_disabled', 
        'auto_sync',
        'created_at',
        'subscription_plan'
    ]
    search_fields = [
        'project_name', 
        'subdomain', 
        'user__username', 
        'github_url',
        'client_name',
        'client_phone',
        'client_email'
    ]
    readonly_fields = [
        'id', 
        'created_at', 
        'updated_at', 
        'deployed_at', 
        'last_synced_at',
        'get_full_url',
        'get_days_until_expiry',
        'get_is_expired',
        'get_client_details'
    ]
    date_hierarchy = 'created_at'
    actions = ['mark_as_disabled', 'mark_as_enabled', 'check_expiry']
    
    fieldsets = (
        ('Basic Information', {
            'fields': (
                'id', 
                'user', 
                'project_name', 
                'subdomain', 
                'github_url', 
                'get_full_url'
            )
        }),
        ('Client Information', {
            'fields': (
                'client_name',
                'client_phone',
                'client_email',
                'client_address',
                'get_client_details'
            ),
            'classes': ('wide',)
        }),
        ('Subscription & Duration', {
            'fields': (
                'subscription_plan', 
                'expires_at', 
                'auto_renew',
                'get_days_until_expiry',
                'get_is_expired'
            )
        }),
        ('Technical Details', {
            'fields': ('port', 'status', 'is_manually_disabled')
        }),
        ('GitHub Sync', {
            'fields': ('last_synced_at', 'last_commit_hash', 'auto_sync')
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at', 'deployed_at')
        }),
        ('Deployment Logs', {
            'fields': ('deployment_log',),
            'classes': ('collapse',)
        }),
    )
    
    def get_client_info(self, obj):
        """Display client name and phone in list view"""
        if obj.client_name:
            return format_html(
                '<strong>{0}</strong><br>'
                '<small style="color: #666;"><i class="bi bi-telephone"></i> {1}</small>',
                obj.client_name,
                obj.client_phone
            )
        return '-'
    get_client_info.short_description = 'Client'
    
    def get_client_details(self, obj):
        """Display full client details in detail view"""
        if not obj.client_name:
            return mark_safe('<span style="color: gray;">No client information available</span>')
        
        email_html = ''
        if obj.client_email:
            email_html = f'''
                <tr>
                    <td style="padding: 8px; font-weight: bold; width: 120px;">Email:</td>
                    <td style="padding: 8px;">
                        <a href="mailto:{obj.client_email}" style="color: #007bff;">
                            {obj.client_email}
                        </a>
                    </td>
                </tr>
            '''
        
        return mark_safe(f'''
            <div style="background: #f8f9fa; padding: 15px; border-radius: 5px; border-left: 4px solid #007bff;">
                <table style="width: 100%; border-collapse: collapse;">
                    <tr>
                        <td style="padding: 8px; font-weight: bold; width: 120px;">Name:</td>
                        <td style="padding: 8px;">{obj.client_name}</td>
                    </tr>
                    <tr>
                        <td style="padding: 8px; font-weight: bold;">Phone:</td>
                        <td style="padding: 8px;">
                            <a href="tel:{obj.client_phone}" style="color: #007bff;">
                                {obj.client_phone}
                            </a>
                        </td>
                    </tr>
                    {email_html}
                    <tr>
                        <td style="padding: 8px; font-weight: bold; vertical-align: top;">Address:</td>
                        <td style="padding: 8px;">{obj.client_address.replace(chr(10), '<br>')}</td>
                    </tr>
                </table>
            </div>
        ''')
    get_client_details.short_description = 'Client Details Card'
    
    def get_status_badge(self, obj):
        """Display status with color badge"""
        colors = {
            'active': '#28a745',
            'pending': '#6c757d',
            'deploying': '#007bff',
            'failed': '#dc3545',
            'stopped': '#ffc107',
            'disabled': '#fd7e14',
            'expired': '#dc3545'
        }
        color = colors.get(obj.status, '#6c757d')
        return format_html(
            '<span style="background-color: {0}; color: white; padding: 3px 10px; '
            'border-radius: 3px; font-weight: bold;">{1}</span>',
            color,
            obj.status.upper()
        )
    get_status_badge.short_description = 'Status'
    
    def get_access_status(self, obj):
        """Display if project can be accessed"""
        try:
            if obj.can_access:
                return mark_safe(
                    '<span style="color: green; font-weight: bold;">✓ Accessible</span>'
                )
            else:
                reasons = []
                if obj.is_manually_disabled:
                    reasons.append('Manually Disabled')
                if obj.is_expired():
                    reasons.append('Expired')
                if obj.status != 'active':
                    reasons.append('Status: {0}'.format(obj.status))
                
                reason_text = ', '.join(reasons) if reasons else 'Not Accessible'
                return format_html(
                    '<span style="color: red; font-weight: bold;">✗ {0}</span>',
                    reason_text
                )
        except Exception as e:
            return format_html('<span style="color: orange;">Error: {0}</span>', str(e))
    get_access_status.short_description = 'Access'
    
    def get_expiry_status(self, obj):
        """Display expiry status"""
        if not obj.expires_at:
            return mark_safe('<span style="color: gray;">No expiry set</span>')
        
        try:
            if obj.is_expired():
                return format_html(
                    '<span style="color: red; font-weight: bold;">EXPIRED</span><br>'
                    '<small>{0}</small>',
                    obj.expires_at.strftime('%b %d, %Y %H:%M')
                )
            
            days_left = (obj.expires_at - timezone.now()).days
            
            if days_left <= 3:
                color = 'red'
            elif days_left <= 7:
                color = 'orange'
            else:
                color = 'green'
            
            return format_html(
                '<span style="color: {0}; font-weight: bold;">{1} days left</span><br>'
                '<small>Expires: {2}</small>',
                color,
                days_left,
                obj.expires_at.strftime('%b %d, %Y')
            )
        except Exception as e:
            return format_html('<span style="color: red;">Error: {0}</span>', str(e))
    get_expiry_status.short_description = 'Expiry'
    
    def get_full_url(self, obj):
        """Display clickable URL"""
        try:
            url = obj.full_url
            if obj.can_access:
                return format_html(
                    '<a href="{0}" target="_blank" style="color: #007bff;">{1}</a>',
                    url,
                    url
                )
            return format_html(
                '<span style="color: gray;">{0} (Not Accessible)</span>',
                url
            )
        except Exception as e:
            return format_html(
                '<span style="color: red;">Error: {0}</span>',
                str(e)
            )
    get_full_url.short_description = 'Full URL'
    
    def get_days_until_expiry(self, obj):
        """Display days until expiry"""
        if not obj.expires_at:
            return 'No expiry set'
        
        try:
            if obj.is_expired():
                days_ago = (timezone.now() - obj.expires_at).days
                return format_html(
                    '<span style="color: red;">Expired {0} days ago</span>',
                    days_ago
                )
            
            days_left = (obj.expires_at - timezone.now()).days
            return format_html("<span>{0} days remaining</span>", days_left)
        except Exception:
            return 'Error calculating expiry'
    get_days_until_expiry.short_description = 'Days Until Expiry'
    
    def get_is_expired(self, obj):
        """Display if project is expired"""
        if obj.is_expired():
            return mark_safe('<span style="color: red; font-weight: bold;">Yes</span>')
        return mark_safe('<span style="color: green;">No</span>')
    get_is_expired.short_description = 'Is Expired?'
    
    # Admin Actions
    def mark_as_disabled(self, request, queryset):
        """Manually disable selected projects"""
        updated = queryset.update(is_manually_disabled=True, status='disabled')
        self.message_user(request, '{0} project(s) marked as disabled.'.format(updated))
    mark_as_disabled.short_description = 'Manually disable selected projects'
    
    def mark_as_enabled(self, request, queryset):
        """Enable selected projects (if not expired)"""
        updated = 0
        for project in queryset:
            if not project.is_expired():
                project.is_manually_disabled = False
                project.status = 'active'
                project.save()
                updated += 1
        
        self.message_user(request, '{0} project(s) enabled. Expired projects were skipped.'.format(updated))
    mark_as_enabled.short_description = 'Enable selected projects (skip expired)'
    
    def check_expiry(self, request, queryset):
        """Check and update expiry status for selected projects"""
        expired_count = 0
        for project in queryset:
            if project.check_and_update_expiry():
                expired_count += 1
        
        if expired_count > 0:
            self.message_user(
                request, 
                '{0} project(s) marked as expired.'.format(expired_count),
                level='warning'
            )
        else:
            self.message_user(request, 'No projects are expired.')
    check_expiry.short_description = 'Check and update expiry status'







@admin.register(StaticWebsite)
class StaticWebsiteAdmin(admin.ModelAdmin):
    list_display = [
        'project_name', 
        'subdomain', 
        'user', 
        'client_name',
        'source_type',
        'status', 
        'duration',
        'expires_at',
        'created_at'
    ]
    list_filter = [
        'status', 
        'source_type',
        'duration',
        'is_manually_disabled',
        'created_at'
    ]
    search_fields = [
        'project_name', 
        'subdomain', 
        'user__username',
        'client_name',
        'client_email',
        'client_phone'
    ]
    readonly_fields = [
        'id',
        'created_at', 
        'updated_at',
        'deployed_at',
        'last_accessed',
        'deploy_path'
    ]
    
    fieldsets = (
        ('Project Information', {
            'fields': (
                'id',
                'user',
                'project_name',
                'subdomain',
                'status'
            )
        }),
        ('Source Configuration', {
            'fields': (
                'source_type',
                'github_url',
                'zip_file'
            )
        }),
        ('Client Information', {
            'fields': (
                'client_name',
                'client_phone',
                'client_email',
                'client_address'
            )
        }),
        ('Subscription & Duration', {
            'fields': (
                'duration',
                'created_at',
                'expires_at',
            )
        }),
        ('Deployment Details', {
            'fields': (
                'deploy_path',
                'deployed_at',
                'last_accessed',
                'deployment_log',
                'is_manually_disabled'
            )
        }),
        ('Timestamps', {
            'fields': (
                'updated_at',
            )
        })
    )
    
    actions = ['enable_websites', 'disable_websites', 'mark_as_expired']
    
    def enable_websites(self, request, queryset):
        """Enable selected websites"""
        count = 0
        for website in queryset:
            if not website.is_expired():
                website.is_manually_disabled = False
                website.status = 'active'
                website.save()
                count += 1
        self.message_user(request, f'{count} website(s) enabled successfully.')
    enable_websites.short_description = "Enable selected websites"
    
    def disable_websites(self, request, queryset):
        """Disable selected websites"""
        queryset.update(is_manually_disabled=True, status='disabled')
        self.message_user(request, f'{queryset.count()} website(s) disabled successfully.')
    disable_websites.short_description = "Disable selected websites"
    
    def mark_as_expired(self, request, queryset):
        """Mark selected websites as expired"""
        queryset.update(status='expired')
        self.message_user(request, f'{queryset.count()} website(s) marked as expired.')
    mark_as_expired.short_description = "Mark as expired"