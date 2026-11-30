from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import User


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (("Branches", {"fields": ("branches",)}),)
    filter_horizontal = UserAdmin.filter_horizontal + ("branches",)
    list_display = UserAdmin.list_display + ("role",)