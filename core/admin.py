from django.contrib import admin
from .models import UserProfile # Yahan apne model ka naam check kar lena

# admin.py
@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    # 'user' ki jagah wo field name use karo jo tumne models.py mein define kiya hai
    # Agar model mein field ka naam 'user' hi hai, toh check karo ki wo sahi se define hai ya nahi.
    list_display = ('id', 'is_verified') # Debug ke liye pehle 'id' try karo
    list_editable = ('is_verified',)
    search_fields = ('id',)