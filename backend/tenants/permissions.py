from rest_framework import permissions

class IsTenantOwner(permissions.BasePermission):
    """Requires the user to have the 'owner' role in their tenant."""
    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        membership = request.user.memberships.first()
        return membership and membership.role == "owner"

class IsTenantAdmin(permissions.BasePermission):
    """Requires the user to have 'owner' or 'admin' role in their tenant."""
    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        membership = request.user.memberships.first()
        return membership and membership.role in ["owner", "admin"]

class IsTenantMember(permissions.BasePermission):
    """Requires the user to be a member of any role in a tenant."""
    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        membership = request.user.memberships.first()
        return membership is not None
