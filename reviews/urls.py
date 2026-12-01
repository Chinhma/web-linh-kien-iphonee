from django.urls import path

from . import views

app_name = 'reviews'

urlpatterns = [
    path('danh-gia/viet/', views.review_create, name='create'),
    path('danh-gia/<int:pk>/sua/', views.review_edit, name='edit'),
    path('danh-gia/<int:pk>/xoa/', views.review_delete, name='delete'),
    path('danh-gia/<int:pk>/huu-ich/', views.review_helpful, name='helpful'),
    path('danh-gia/san-pham/<int:product_id>/', views.product_reviews_api, name='product_reviews'),
    path('tai-khoan/danh-gia/', views.my_reviews, name='mine'),
]
