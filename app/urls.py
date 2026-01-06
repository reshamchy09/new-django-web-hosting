from django.urls import path
from . import views

urlpatterns = [
    path('', views.index, name='index'),
    path('signup/', views.signup_view, name='signup'),
    path('unknow/', views.unknow, name='unknow'),
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('dashboard/', views.dashboard, name='dashboard'),
    path('create-project/', views.create_project, name='create_project'),
    path('project/<uuid:project_id>/', views.project_detail, name='project_detail'),
    path('project/<uuid:project_id>/delete/', views.delete_project, name='delete_project'),
    path('project/<uuid:project_id>/sync/', views.sync_project, name='sync_project'),
    path('project/<uuid:project_id>/toggle/', views.toggle_project, name='toggle_project'),
    path('project/<uuid:project_id>/restart/', views.restart_project, name='restart_project'),
    path('project/<uuid:project_id>/update-subscription/', views.update_project_subscription, name='update_project_subscription'),


 # Static Website URLs
    path('static-websites/', views.static_websites_dashboard, name='static_websites_dashboard'),
    path('static-websites/create/', views.create_static_website, name='create_static_website'),
    path('static-websites/<uuid:website_id>/', views.static_website_detail, name='static_website_detail'),
    path('static-websites/<uuid:website_id>/toggle/', views.toggle_static_website, name='toggle_static_website'),
    path('static-websites/<uuid:website_id>/renew/', views.renew_static_website, name='renew_static_website'),
    path('static-websites/<uuid:website_id>/redeploy/', views.redeploy_static_website, name='redeploy_static_website'),
    path('static-websites/<uuid:website_id>/delete/', views.delete_static_website, name='delete_static_website'),
]
