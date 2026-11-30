from django.contrib.auth.models import Group

from .models import User

PASSWORD = "pass12345"


def make_user(username, role=None, branches=(), **extra):
    user = User.objects.create_user(username, password=PASSWORD, **extra)
    if role:
        user.groups.add(Group.objects.get(name=role))
    if branches:
        user.branches.set(branches)
    return user