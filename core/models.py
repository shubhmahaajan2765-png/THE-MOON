from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone
from djongo.models import ObjectIdField


class MongoModel(models.Model):
    id = ObjectIdField(db_column='_id')

    class Meta:
        abstract = True


class UserProfile(MongoModel):
    following = models.ManyToManyField('self', symmetrical=False, related_name='followers', blank=True)
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    user_id = models.CharField(max_length=50, unique=True)
    password = models.CharField(max_length=255)
    former_user_ids = models.JSONField(default=list, blank=True)
    email_address = models.EmailField(null=True, blank=True)
    phone_number = models.CharField(max_length=15, null=True, blank=True)
    contact_method = models.CharField(max_length=10)
    dob = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=20)
    user_expectation = models.TextField(null=True, blank=True)
    private_personal_details = models.JSONField(default=dict, blank=True)
    profile_picture = models.ImageField(upload_to='profile_pics/', null=True, blank=True)
    address_line_1 = models.CharField(max_length=255)
    city = models.CharField(max_length=100)
    zip_code = models.CharField(max_length=10)
    country = models.CharField(max_length=100)
    reset_password_token = models.CharField(max_length=10, blank=True)
    otp_created_at = models.DateTimeField(null=True, blank=True)
    chat_lock_type = models.CharField(max_length=20, blank=True, null=True, default='unlocked')  # 'locked' ya 'unlocked'
    chat_lock_value = models.CharField(max_length=255, blank=True, null=True)  # Password ya pattern ke liye
    chat_theme_colour = models.CharField(max_length=20, blank=True, null=True, default='default')  # Future ke liye
    chat_bubble_style = models.CharField(max_length=20, blank=True, null=True, default='default')  # Future ke liye
    blocked_users = models.ManyToManyField('self', symmetrical=False, related_name='blocked_by_me')
    is_private = models.BooleanField(default=False)
    who_can_story = models.CharField(max_length=20, default='all_over') # all_over, trackers, no_one, custom
    who_can_comment = models.CharField(max_length=20, default='all_over')
    who_can_message = models.CharField(max_length=20, default='all_over')
    who_can_radio = models.CharField(max_length=20, default='all_over')
    who_can_add_group = models.CharField(max_length=20, default='all_over')
    who_can_like = models.CharField(max_length=20, default='all_over')
    who_can_see_like = models.CharField(max_length=20, default='all_over')
    who_can_story_comment = models.CharField(max_length=20, default='all_over')
    who_can_read = models.CharField(max_length=20, default='all_over')
    who_can_share = models.CharField(max_length=20, default='all_over')
    custom_selected_users = models.JSONField(default=list)  # Custom option ke liye selected users ki list
    two_factor_auth = models.BooleanField(default=False)
    security_question = models.CharField(max_length=255, null=True, blank=True)
    security_answer = models.CharField(max_length=255, null=True, blank=True)
    last_device_id = models.CharField(max_length=255, null=True, blank=True) # Device tracking ke liye
    owner_phone = models.CharField(max_length=15, null=True, blank=True)
    profile_pic=models.ImageField(upload_to='dps/', default='default.jpg')  # Profile picture field
    rest_until=models.DateTimeField(null=True, blank=True)  # Account rest ke liye field
    stars = models.PositiveIntegerField(default=0)  # User ke stars (reputation) ke liye field
    is_verified = models.BooleanField(default=False)
    location = models.CharField(max_length=100, null=True, blank=True)
    birthday = models.DateField(null=True, blank=True)
    website_link = models.URLField(max_length=200, null=True, blank=True)
    email = models.EmailField(null=True, blank=True)
    phone = models.CharField(max_length=15, null=True, blank=True)
    other_info = models.CharField(max_length=200, null=True, blank=True)
      
    # Optional: Instagram/Twitter handles ke liye
    social_handle = models.CharField(max_length=50, null=True, blank=True)

    def is_on_rest(self):
        if self.rest_until and timezone.now() < self.rest_until:
            return True
        return False
        

# models.py
class Notification(MongoModel):
    # Kise notification bhejni hai
    user_id = models.CharField(max_length=100) 
    
    # Kisne action liya (Follow/Unfollow karne waale ki ID)
    sender_id = models.CharField(max_length=100, null=True, blank=True) 
    

    #to like
    display_id = models.CharField(max_length=100, null=True, blank=True)
    
    # Alert ka type (FOLLOW, FOLLOW_ALERT, etc.)
    notification_type = models.CharField(max_length=20) 
    
    # Message (e.g., "unfollowed you" or "started following you!")
    message = models.TextField()
    
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"To: {self.user_id} - {self.message}"

class LoginApprovalRequest(MongoModel):
    STATUS_CHOICES = (
        ('pending', 'Pending'),
        ('approved', 'Approved'),
        ('denied', 'Denied'),
        ('expired', 'Expired'),
    )

    user = models.ForeignKey(
        UserProfile,
        on_delete=models.CASCADE,
        related_name='login_approval_requests',
    )
    device_info = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='pending')
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    responded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

class follower_following(MongoModel):
    follower_id = models.CharField(max_length=50)
    following_id = models.CharField(max_length=50)
    is_close_friends = models.BooleanField(default=False)

    class Meta:
        unique_together = ('follower_id', 'following_id')


class TrackRequest(MongoModel):
    requester_id = models.CharField(max_length=50)
    target_id = models.CharField(max_length=50)
    status = models.CharField(max_length=20, default='pending')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('requester_id', 'target_id')

class UserPost(MongoModel):
    author = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='user_posts')
    post_caption = models.TextField(null=True, blank=True)
    post_location = models.CharField(max_length=255, null=True, blank=True)
    post_music = models.CharField(max_length=255, null=True, blank=True)
    post_image = models.FileField(upload_to='user_timeline_posts/', null=True, blank=True)
    media_type = models.CharField(max_length=10, choices=[('image', 'Image'), ('video', 'Video')], default='image')
    allow_gallery_save = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    is_reel = models.BooleanField(default=False)  # Reels ke liye flag
    # 🚨 FIX 1: Likes track karne ke liye ManyToMany relation set kiya
    likes = models.ManyToManyField(UserProfile, related_name='liked_posts', blank=True)
    allow_stars = models.BooleanField(default=True)  # Stars allow karne ke liye flag
    total_stars = models.IntegerField(default=0)  # Total stars count


    def __str__(self):
        return f"Post by @{self.author.user_id}"

    # 🚨 FIX 2: Template ka error resource handle karne ke liye real-time property built ki
    @property
    def total_likes(self):
        return self.likes.count()

class PostStar(models.Model):
    post = models.ForeignKey(UserPost, on_delete=models.CASCADE, related_name='stars')
    user = models.ForeignKey('UserProfile', on_delete=models.CASCADE)
    stars_given = models.IntegerField(default=0)  # Max 5 per user

    class Meta:
        unique_together = ('post', 'user')
    
class Story(MongoModel):
    author = models.ForeignKey('UserProfile', on_delete=models.CASCADE, related_name='stories')
    story_media = models.FileField(upload_to='story_media/')
    media_type = models.CharField(max_length=10, choices=[('image', 'Image'), ('video', 'Video')])
    caption = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    viewers = models.ManyToManyField('UserProfile', related_name='viewed_stories', blank=True)
    hidden_from = models.ManyToManyField('UserProfile', related_name='hidden_stories', blank=True)
    # --- Naye Fields ---
    # Privacy: 'public' (sab ke liye), 'close_friends' (sirf selected logo ke liye)
    privacy = models.CharField(max_length=20, default='public', choices=[('public', 'Public'), ('close', 'Close Friends')])
    
    # Mentions aur Hashtags ke liye JSONField (Best for flexibility)
    mentions = models.JSONField(default=list, blank=True, help_text="List of User IDs mentioned")
    hashtags = models.JSONField(default=list, blank=True, help_text="List of hashtags used")

    music_title = models.CharField(max_length=255, null=True, blank=True)
    music_artist = models.CharField(max_length=255, null=True, blank=True)
    music_url = models.URLField(null=True, blank=True)
    music_start_seconds = models.FloatField(default=0)
    music_duration_seconds = models.PositiveSmallIntegerField(default=15)
    music_embedded = models.BooleanField(default=False)
    allow_gallery_save = models.BooleanField(default=True)

    def __str__(self):
        return f"Story by {self.author.user_id} - {self.created_at.strftime('%Y-%m-%d %H:%M')}"

    class Meta:
        ordering = ['-created_at'] # Nayi stories upar dikhengi


class StoryView(MongoModel):
    story = models.ForeignKey(Story, on_delete=models.CASCADE, related_name='story_views')
    viewer_id = models.CharField(max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)


class StoryComment(MongoModel):
    story = models.ForeignKey(Story, on_delete=models.CASCADE, related_name='comments')
    user = models.ForeignKey('UserProfile', on_delete=models.CASCADE)
    comment_text = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)


    def __str__(self):
        return f"Comment by {self.user.user_id} on Story {self.story.id}"
    
class VoiceNote(MongoModel):
    user = models.ForeignKey(UserProfile, on_delete=models.CASCADE)
    audio_file = models.FileField(upload_to='voice_notes/')
    created_at = models.DateTimeField(auto_now_add=True)


class VoiceNoteLike(MongoModel):
    voice = models.ForeignKey(VoiceNote, on_delete=models.CASCADE, related_name='voice_likes')
    user = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='liked_voice_notes')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('voice', 'user')


class VoiceNoteComment(MongoModel):
    voice = models.ForeignKey(VoiceNote, on_delete=models.CASCADE, related_name='voice_comments')
    user = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='voice_note_comments')
    audio_file = models.FileField(upload_to='voice_comments/', null=True, blank=True)
    text = models.CharField(max_length=500, blank=True, default='')
    duration_seconds = models.FloatField(default=0.0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']

class MoonGroup(MongoModel):
    name = models.CharField(max_length=100)
    members = models.ManyToManyField(UserProfile, related_name='moon_groups')
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

class Message(MongoModel):
    sender = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='sent_messages')
    receiver = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='received_messages')
    body = models.TextField(null=True, blank=True)
    
    # 📸 Image Note ke liye ye field zaroori hai
    post_media = models.FileField(upload_to='chat_media/', null=True, blank=True)
    
    # Optional: Video ya Voice ke liye (Future ke liye)
    audio_file = models.FileField(upload_to='chat_audio/', null=True, blank=True)
    video_note = models.FileField(upload_to='chat_video/', null=True, blank=True)
    
    timestamp = models.DateTimeField(auto_now_add=True)
    is_read = models.BooleanField(default=False)

    voice_note = models.FileField(upload_to='voices/', null=True, blank=True)

    is_seen = models.BooleanField(default=False)  # Seen status ke liye
    vanish_on_seen = models.BooleanField(default=False)  # Vanish mode ke liye

    #pinned 
    is_pinned = models.BooleanField(default=False)  # Pin status ke liye

    #delete 
    deleted_for = models.JSONField(default=list, blank=True)  # List of user_ids for whom the message is deleted

    def __str__(self):
        return f"{self.sender.user_id} to {self.receiver.user_id}"
    
   
class BlockList(MongoModel):
    blocker = models.ForeignKey(UserProfile, related_name='blocking', on_delete=models.CASCADE)
    blocked = models.ForeignKey(UserProfile, related_name='blocked_by', on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.blocker.user_id} blocked {self.blocked.user_id}"

class MoonUser(AbstractUser):
    id = ObjectIdField(db_column='_id')
    # 'username' ki jagah 'user_id' ko unique identity banayein
    user_id = models.CharField(max_length=50, unique=True)
    profile_picture = models.ImageField(upload_to='profile_pics/', blank=True, null=True)
    user_expectation = models.TextField(max_length=500, blank=True)
    
    # Links
    website_link = models.URLField(blank=True, null=True)
    instagram_link = models.URLField(blank=True, null=True)

    # Relationship (Followers/Following)
    # Isse aap user.following_set.all() use kar payenge
    trackers = models.ManyToManyField('self', symmetrical=False, related_name='tracking', blank=True)

    def __str__(self):
        return self.user_id

class Post(MongoModel):
    # 'user' field ko MoonUser se sahi se connect karein
    user = models.ForeignKey(MoonUser, on_delete=models.CASCADE, related_name='posts')
    post_media = models.FileField(upload_to='posts/')
    media_type = models.CharField(max_length=10, choices=[('image', 'Image'), ('video', 'Video')])
    caption = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Post by {self.user.user_id} at {self.created_at}"


class PostLike(MongoModel):
    post = models.ForeignKey(UserPost, on_delete=models.CASCADE, related_name='liked_by')
    user = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='user_likes')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('post', 'user') # Duplicate like rokne ke liye

    def __str__(self):
        return f"{self.user.user_id} liked {self.post.id}"

class PostView(MongoModel):
    post = models.ForeignKey(UserPost, on_delete=models.CASCADE, related_name='post_views')
    viewer_id = models.CharField(max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('post', 'viewer_id')

class PostComment(MongoModel):
    post = models.ForeignKey(UserPost, on_delete=models.CASCADE, related_name='comments')
    author = models.ForeignKey(UserProfile, on_delete=models.CASCADE) 
    text = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

class PostShare(MongoModel):
    post = models.ForeignKey(UserPost, on_delete=models.CASCADE, related_name='shares')
    shared_by = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='my_shares')
    shared_to = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='received_shares')
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.shared_by.user_id} shared to {self.shared_to.user_id}"
    
class SearchHistory(MongoModel):
    user = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='my_searches')
    searched_user_id = models.CharField(max_length=100) # Jiski ID search ki
    timestamp = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.user.user_id} searched {self.searched_user_id}"
    
class SavedPost(MongoModel):
    user = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='saved_posts')
    post = models.ForeignKey(UserPost, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'post') # Ek post ek hi baar save ho sake


class SavedChatMessage(MongoModel):
    user = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='saved_chat_messages')
    message = models.ForeignKey(Message, on_delete=models.CASCADE, related_name='saved_by_users')
    created_at = models.DateTimeField(auto_now_add=True)


class HiddenPersonalChat(MongoModel):
    owner = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='hidden_chats_created')
    partner = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='hidden_chats_received')
    pair_key = models.CharField(max_length=64, unique=True)
    code_hash = models.CharField(max_length=128)
    is_unlocked = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)


class MoonHelpRequest(MongoModel):
    # 'on_python_msg' ko hata kar 'on_delete' likho
    user = models.ForeignKey('UserProfile', on_delete=models.CASCADE)
    title = models.CharField(max_length=200)
    issue_description = models.TextField()
    status = models.CharField(max_length=20, default='Received')
    created_at = models.DateTimeField(auto_now_add=True)

class DPHistory(MongoModel):
    user = models.ForeignKey(UserProfile, on_delete=models.CASCADE)
    image = models.ImageField(upload_to='dp_history/')
    saved_at = models.DateTimeField(auto_now_add=True) # Ye change karein)


class PasswordChangeHistory(MongoModel):
    user = models.ForeignKey(
        UserProfile,
        on_delete=models.CASCADE,
        related_name='password_change_history',
    )
    changed_at = models.DateTimeField(auto_now_add=True)


class Product(MongoModel):
    seller = models.ForeignKey(UserProfile, on_delete=models.CASCADE)
    name = models.CharField(max_length=100)
    description = models.TextField()
    price = models.DecimalField(max_digits=10, decimal_places=2)
    seller_contact_phone = models.CharField(max_length=20, blank=True, default='')
    image = models.ImageField(upload_to='products/')
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.name} by {self.seller.user_id}"
    
class MarketOrder(MongoModel):
    # Order karne wala user
    buyer = models.ForeignKey(UserProfile, related_name='orders', on_delete=models.CASCADE)
    
    # Order kiya gaya product
    product = models.ForeignKey(Product, on_delete=models.CASCADE)

    receiver_name = models.CharField(max_length=100, blank=True, default='')
    receiver_phone = models.CharField(max_length=20, blank=True, default='')
    delivery_address = models.TextField(blank=True, default='')
    city = models.CharField(max_length=100, blank=True, default='')
    state = models.CharField(max_length=100, blank=True, default='')
    postal_code = models.CharField(max_length=12, blank=True, default='')
    landmark = models.CharField(max_length=200, blank=True)
    alternate_receiver_name = models.CharField(max_length=100, blank=True)
    alternate_receiver_phone = models.CharField(max_length=20, blank=True)
    alternate_receiver_relationship = models.CharField(max_length=60, blank=True)
    delivery_instructions = models.TextField(blank=True)
    
    # Order kab hua
    ordered_at = models.DateTimeField(auto_now_add=True)
    
    # Order status (Optional: track karne ke liye ki pending hai ya completed)
    status = models.CharField(max_length=20, default='Pending')

    def __str__(self):
        return f"Order by {self.buyer.user_id} for {self.product.name}"


class MarketOrderUpdate(MongoModel):
    UPDATE_TYPES = (
        ('tracking', 'Tracking'),
        ('complaint', 'Complaint'),
        ('feedback', 'Feedback'),
    )

    order = models.ForeignKey(
        MarketOrder,
        related_name='updates',
        on_delete=models.CASCADE,
    )
    updated_by = models.ForeignKey(UserProfile, on_delete=models.CASCADE)
    update_type = models.CharField(max_length=20, choices=UPDATE_TYPES)
    status = models.CharField(max_length=30, blank=True)
    location = models.CharField(max_length=200, blank=True)
    expected_delivery = models.DateField(null=True, blank=True)
    category = models.CharField(max_length=60, blank=True)
    message = models.TextField(blank=True)
    rating = models.PositiveSmallIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']

class QA_Session(MongoModel):
    author = models.ForeignKey(UserProfile, on_delete=models.CASCADE)
    question = models.TextField()
    is_poll = models.BooleanField(default=False) # Options hain ya nahi
    # Options (Agar is_poll True hai tabhi use honge)
    opt1 = models.CharField(max_length=200, null=True, blank=True)
    opt2 = models.CharField(max_length=200, null=True, blank=True)
    opt3 = models.CharField(max_length=200, null=True, blank=True)
    opt4 = models.CharField(max_length=200, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

class QA_Answer(MongoModel):
    question = models.ForeignKey(QA_Session, on_delete=models.CASCADE, related_name='answers')
    author = models.ForeignKey(UserProfile, on_delete=models.CASCADE)
    text = models.TextField()
    # 🟢 Status Tracker: null = checking/pending, True = Right, False = Wrong
    is_correct = models.BooleanField(null=True, blank=True) 
    created_at = models.DateTimeField(auto_now_add=True)

class MemoryFolder(MongoModel):
    user = models.ForeignKey(UserProfile, on_delete=models.CASCADE)
    memory_name = models.CharField(max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)

class StoryMemory(MongoModel):
    folder = models.ForeignKey(MemoryFolder, on_delete=models.CASCADE, related_name='stories')
    story_media = models.FileField(upload_to='memories/')
    media_type = models.CharField(max_length=10) # image or video
    original_story = models.ForeignKey(Story, on_delete=models.SET_NULL, null=True, blank=True)
    original_post = models.ForeignKey(UserPost, on_delete=models.SET_NULL, null=True, blank=True)
    music_title = models.CharField(max_length=255, null=True, blank=True)
    music_artist = models.CharField(max_length=255, null=True, blank=True)
    music_url = models.URLField(null=True, blank=True)
    music_start_seconds = models.FloatField(default=0)
    music_duration_seconds = models.PositiveSmallIntegerField(default=15)
    music_embedded = models.BooleanField(default=False)
    caption = models.TextField(null=True, blank=True)
    saved_at = models.DateTimeField(auto_now_add=True)

class Group(MongoModel):
    name = models.CharField(max_length=100)
    dp = models.ImageField(upload_to='group_dps/', blank=True, null=True) # Ye field add karo
    created_by = models.ForeignKey(UserProfile, on_delete=models.CASCADE)
    members = models.ManyToManyField(UserProfile, related_name='moon_group_members')
    admin_ids = models.JSONField(default=list, blank=True)
    member_blocks = models.JSONField(default=dict, blank=True)
    wallpaper = models.ImageField(upload_to='group_wallpapers/', blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    
    def __str__(self):
        return self.name
    
class GroupMessage(MongoModel):
    group = models.ForeignKey(Group, on_delete=models.CASCADE)
    sender = models.ForeignKey(UserProfile, on_delete=models.CASCADE)
    body = models.TextField(blank=True, null=True)  # Blank isliye taaki agar sirf photo bje toh error na aaye
    image = models.ImageField(upload_to='group_chats/', blank=True, null=True)  # Ye photo/media save karega
    is_system = models.BooleanField(default=False)
    timestamp = models.DateTimeField(auto_now_add=True)

class GroupReadState(MongoModel):
    group = models.ForeignKey(Group, on_delete=models.CASCADE, related_name='read_states')
    user = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='group_read_states')
    last_read_at = models.DateTimeField()

class OpenMessage(MongoModel):
    sender = models.ForeignKey(UserProfile, on_delete=models.CASCADE)
    body = models.TextField()
    visibility = models.CharField(max_length=20) # 'everyone', 'tracking', 'trackers', 'custom'
    allowed_users = models.ManyToManyField(UserProfile, related_name='visible_messages', blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)

class Report(MongoModel):
    reporter = models.ForeignKey(UserProfile, related_name='reports_made', on_delete=models.CASCADE)
    reported_user = models.ForeignKey(UserProfile, related_name='reports_received', on_delete=models.CASCADE)
    reason = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)


class ProfileCard(MongoModel):
    RED = 'red'
    GREEN = 'green'
    CARD_TYPE_CHOICES = (
        (RED, 'Red warning'),
        (GREEN, 'Green congratulations'),
    )

    sender = models.ForeignKey(
        UserProfile,
        related_name='profile_cards_sent',
        on_delete=models.CASCADE,
    )
    recipient = models.ForeignKey(
        UserProfile,
        related_name='profile_cards_received',
        on_delete=models.CASCADE,
    )
    card_type = models.CharField(max_length=5, choices=CARD_TYPE_CHOICES)
    reason = models.CharField(max_length=300)
    consequences = models.CharField(max_length=300, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)


class LiveRadioRoom(MongoModel):
    STATUS_LIVE = 'live'
    STATUS_ENDED = 'ended'
    STATUS_SAVED_HISTORY = 'saved_history'
    STATUS_POSTED = 'posted'
    MIC_EVERYONE = 'everyone'
    MIC_NONE = 'none'
    MIC_MANUAL = 'manual'

    host = models.ForeignKey(
        UserProfile,
        related_name='hosted_radio_rooms',
        on_delete=models.CASCADE,
    )
    title = models.CharField(max_length=120)
    description = models.TextField(blank=True, default='')
    status = models.CharField(max_length=20, default=STATUS_LIVE)
    mic_policy = models.CharField(max_length=20, default=MIC_EVERYONE)
    allowed_speaker_ids = models.JSONField(default=list, blank=True)
    muted_chat_user_ids = models.JSONField(default=list, blank=True)
    blocked_user_ids = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    posted_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f'LiveRadio({self.title} by @{self.host.user_id})'


class LiveRadioParticipant(MongoModel):
    STATE_JOINED = 'joined'
    STATE_LEFT = 'left'
    STATE_BLOCKED = 'blocked'

    room = models.ForeignKey(
        LiveRadioRoom,
        related_name='participants',
        on_delete=models.CASCADE,
    )
    user = models.ForeignKey(
        UserProfile,
        related_name='radio_participations',
        on_delete=models.CASCADE,
    )
    state = models.CharField(max_length=20, default=STATE_JOINED)
    joined_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(default=timezone.now)


class LiveRadioSegment(MongoModel):
    TYPE_AUDIO = 'audio'
    TYPE_TEXT = 'text'
    TYPE_SYSTEM = 'system'

    room = models.ForeignKey(
        LiveRadioRoom,
        related_name='segments',
        on_delete=models.CASCADE,
    )
    speaker = models.ForeignKey(
        UserProfile,
        related_name='radio_segments',
        on_delete=models.CASCADE,
    )
    seq = models.IntegerField(default=1)
    segment_type = models.CharField(max_length=12, default=TYPE_AUDIO)
    audio_file = models.FileField(upload_to='radio_segments/', null=True, blank=True)
    message_text = models.CharField(max_length=500, blank=True, default='')
    duration_seconds = models.FloatField(default=0.0)
    created_at = models.DateTimeField(auto_now_add=True)


class ActiveVoiceRecording(MongoModel):
    STATUS_RECORDING = 'recording'
    STATUS_STOPPED = 'stopped'
    STATUS_FINISHED = 'finished'

    user = models.ForeignKey(
        UserProfile,
        related_name='active_voice_recordings',
        on_delete=models.CASCADE,
    )
    room = models.ForeignKey(
        LiveRadioRoom,
        related_name='source_voice_recordings',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    title = models.CharField(max_length=120, blank=True, default='')
    status = models.CharField(max_length=20, default=STATUS_RECORDING)
    started_at = models.DateTimeField(default=timezone.now)
    last_ping_at = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f'VoiceRec(@{self.user.user_id}, {self.status})'


class LiveRadioShowLike(MongoModel):
    room = models.ForeignKey(
        LiveRadioRoom,
        related_name='show_likes',
        on_delete=models.CASCADE,
    )
    user = models.ForeignKey(
        UserProfile,
        related_name='liked_radio_shows',
        on_delete=models.CASCADE,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('room', 'user')


class LiveRadioVoiceComment(MongoModel):
    room = models.ForeignKey(
        LiveRadioRoom,
        related_name='voice_comments',
        on_delete=models.CASCADE,
    )
    user = models.ForeignKey(
        UserProfile,
        related_name='radio_voice_comments',
        on_delete=models.CASCADE,
    )
    audio_file = models.FileField(upload_to='radio_voice_comments/')
    duration_seconds = models.FloatField(default=0.0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']