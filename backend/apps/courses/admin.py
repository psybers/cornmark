from django.contrib import admin

from apps.courses.models import Course, CourseMember


@admin.register(Course)
class CourseAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    list_display = ("name", "created_at")
    search_fields = ("name",)


@admin.register(CourseMember)
class CourseMemberAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    list_display = ("course", "user", "role", "created_at")
    list_filter = ("role",)
    search_fields = ("user__email", "course__name")
