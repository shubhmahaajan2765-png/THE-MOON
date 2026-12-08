from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0016_storymemory_saved_post_music'),
    ]

    operations = [
        migrations.AddField(
            model_name='userpost',
            name='allow_gallery_save',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='story',
            name='allow_gallery_save',
            field=models.BooleanField(default=False),
        ),
    ]
