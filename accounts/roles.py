class Role:
    SUPER_ADMIN = "Super Admin"
    BRANCH_ADMIN = "Branch Admin"
    STAFF = "Staff"

    # Priority order: highest privilege first
    ALL = (SUPER_ADMIN, BRANCH_ADMIN, STAFF)