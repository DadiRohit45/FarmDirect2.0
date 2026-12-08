from django.urls import path
from . import views

urlpatterns = [
    path('health/', views.health_check, name='health_check'),
    path('auth/register/', views.register_user, name='register_user'),
    path('auth/login/', views.sign_in_user, name='sign_in_user'),
    path('auth/profile/', views.update_profile_view, name='update_profile'),
    path('farmers/', views.get_farmers, name='get_farmers'),
    path('zones/', views.get_zones, name='get_zones'),
    path('orders/', views.orders_view, name='orders_view'),
    path('orders/<str:order_id>/', views.order_detail_view, name='order_detail'),
    path('orders/<str:order_id>/verify-otp/', views.verify_order_otp_view, name='verify_order_otp'),
    path('orders/<str:order_id>/reissue-otp/', views.reissue_order_otp_view, name='reissue_order_otp'),
    path('products/', views.products_view, name='products_view'),
    path('products/<str:product_id>/', views.product_detail_view, name='product_detail'),
    path('ai/gemini/', views.gemini_chat, name='gemini_chat'),
]
