from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import validate_password
from django.db import transaction
from rest_framework import serializers

from branches.models import Branch
from branches.serializers import BranchSerializer
from .models import User
from .roles import Role


class MeSerializer(serializers.ModelSerializer):
    role = serializers.CharField(read_only=True)
    branches = BranchSerializer(source="accessible_branches", many=True, read_only=True)

    class Meta:
        model = User
        fields = ["id", "username", "email", "first_name", "last_name", "role", "branches"]


class UserSerializer(serializers.ModelSerializer):
    role = serializers.ChoiceField(choices=Role.ALL)
    branch_ids = serializers.PrimaryKeyRelatedField(
        source="branches", many=True, queryset=Branch.objects.all(), required=False
    )
    password = serializers.CharField(
        write_only=True, required=False, validators=[validate_password]
    )

    class Meta:
        model = User
        fields = ["id", "username", "email", "first_name", "last_name",
                  "password", "role", "branch_ids", "is_active"]
        read_only_fields = ["id"]

    def validate(self, attrs):
        actor = self.context["request"].user
        instance = self.instance

        if instance is None and not attrs.get("password"):
            raise serializers.ValidationError({"password": "This field is required."})

        role = attrs.get("role", instance.role if instance else None)
        branches = attrs.get(
            "branches", list(instance.branches.all()) if instance else []
        )

        if not actor.is_super_admin:
            if role != Role.STAFF:
                raise serializers.ValidationError(
                    {"role": "Branch Admins can only manage Staff users."}
                )
            allowed = set(actor.branches.values_list("pk", flat=True))
            if not {b.pk for b in branches} <= allowed:
                raise serializers.ValidationError(
                    {"branch_ids": "You can only assign your own branches."}
                )

        if role != Role.SUPER_ADMIN and not branches:
            raise serializers.ValidationError(
                {"branch_ids": "At least one branch is required for this role."}
            )
        return attrs

    @transaction.atomic
    def create(self, validated_data):
        role = validated_data.pop("role")
        branches = validated_data.pop("branches", [])
        password = validated_data.pop("password")
        user = User(**validated_data)
        user.set_password(password)
        user.save()
        user.branches.set(branches)
        user.groups.set([Group.objects.get(name=role)])
        return user

    @transaction.atomic
    def update(self, instance, validated_data):
        role = validated_data.pop("role", None)
        branches = validated_data.pop("branches", None)
        password = validated_data.pop("password", None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        if password:
            instance.set_password(password)
        instance.save()
        if branches is not None:
            instance.branches.set(branches)
        if role:
            instance.groups.set([Group.objects.get(name=role)])
            instance.__dict__.pop("role", None)  # clear cached_property
        return instance