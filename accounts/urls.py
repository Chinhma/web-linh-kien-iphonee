from django.urls import path

from . import views

app_name = 'accounts'

urlpatterns = [
    path('dang-nhap/', views.login_view, name='login'),
    path('dang-ky/', views.register_view, name='register'),
    path('dang-xuat/', views.logout_view, name='logout'),
    # Quên mật khẩu bằng mã OTP qua email (3 bước)
    path('quen-mat-khau/', views.password_reset_request, name='password_reset'),
    path('quen-mat-khau/xac-minh/', views.password_reset_verify, name='password_reset_verify'),
    path('quen-mat-khau/gui-lai/', views.password_reset_resend, name='password_reset_resend'),
    path('quen-mat-khau/doi-email/', views.password_reset_change_email, name='password_reset_change_email'),
    path('quen-mat-khau/dat-lai/', views.password_reset_set, name='password_reset_set'),
    path('quen-mat-khau/hoan-tat/', views.password_reset_complete, name='password_reset_complete'),
    # Link cũ (gửi đường link) -> chuyển về bước 1
    path('quen-mat-khau/da-gui/', views.password_reset_legacy, name='password_reset_done'),
    path('dat-lai-mat-khau/hoan-tat/', views.password_reset_legacy),
    path('dat-lai-mat-khau/<uidb64>/<token>/', views.password_reset_legacy, name='password_reset_confirm'),
    path('tai-khoan/', views.overview, name='overview'),
    path('tai-khoan/thong-tin/', views.profile_view, name='profile'),
    path('tai-khoan/dia-chi/', views.addresses, name='addresses'),
    path('tai-khoan/dia-chi/them/', views.address_save, name='address_add'),
    path('tai-khoan/dia-chi/<int:pk>/sua/', views.address_save, name='address_edit'),
    path('tai-khoan/dia-chi/<int:pk>/xoa/', views.address_delete, name='address_delete'),
    path('tai-khoan/dia-chi/<int:pk>/mac-dinh/', views.address_default, name='address_default'),
    path('tai-khoan/doi-mat-khau/', views.change_password, name='change_password'),
    path('tai-khoan/tro-chuyen/', views.chat_history, name='chat_history'),
]
