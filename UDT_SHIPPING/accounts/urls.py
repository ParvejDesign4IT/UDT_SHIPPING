from django.urls import path

from .views import (
    DeleteUserView, EditUserView, RegisterUserView, ShipmentAssignView,
    UserListView, UserPasswordView, UserShipmentsView,
)

urlpatterns = [
    path("users/", UserListView.as_view(), name="user_list"),
    path("users/register/", RegisterUserView.as_view(), name="register_user"),
    path("users/<int:pk>/edit/", EditUserView.as_view(), name="edit_user"),
    path("users/<int:pk>/password/", UserPasswordView.as_view(), name="user_password"),
    path("users/<int:pk>/shipments/", UserShipmentsView.as_view(), name="user_shipments"),
    path("users/<int:pk>/delete/", DeleteUserView.as_view(), name="delete_user"),
    path("shipments/<str:shipment_id>/assign/", ShipmentAssignView.as_view(), name="shipment_assign"),
]