from django.conf import settings
from django.db import models


class PhotoPolicy(models.Model):
    school = models.OneToOneField("core.School", on_delete=models.CASCADE)
    enabled = models.BooleanField(default=False)


class Portrait(models.Model):
    # Do not load the binary data with the regular student roster.
    student = models.OneToOneField("core.Student", related_name="portrait", on_delete=models.CASCADE)
    school = models.ForeignKey("core.School", on_delete=models.CASCADE)
    jpeg = models.BinaryField()
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    updated_at = models.DateTimeField(auto_now=True)
