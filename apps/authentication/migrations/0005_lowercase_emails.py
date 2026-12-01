from django.db import migrations


def lowercase_emails(apps, schema_editor):
    """Login lowercases the typed email, so stored emails must be lowercase.
    Skip any account whose lowercase form is already taken."""
    User = apps.get_model('authentication', 'User')
    taken = set(User.objects.values_list('email', flat=True))
    for user in User.objects.all():
        low = user.email.strip().lower()
        if low != user.email and low not in taken:
            taken.discard(user.email)
            taken.add(low)
            User.objects.filter(pk=user.pk).update(email=low)


class Migration(migrations.Migration):
    dependencies = [('authentication', '0004_alter_user_options_alter_user_groups_and_more')]
    operations = [migrations.RunPython(lowercase_emails, migrations.RunPython.noop)]
