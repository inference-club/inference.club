from django.apps import AppConfig


class InferenceConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.inference"

    def ready(self):
        # Registers the post_save receivers that give finished songs cover art.
        from . import covers  # noqa: F401

        # A deleted asset takes its stored previews with it.
        from django.db.models.signals import post_delete

        from .models import MediaAsset
        from .thumbs import can_thumb, delete_thumbs

        def drop_previews(sender, instance, **kwargs):
            if can_thumb(instance):
                delete_thumbs(instance)

        post_delete.connect(
            drop_previews, sender=MediaAsset, weak=False, dispatch_uid="drop-previews")
