import json
import tempfile
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.contrib.messages.storage.fallback import FallbackStorage
from django.db.models import Q
from django.http import Http404
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import ActiveVoiceRecording, BlockList, DPHistory, Group, GroupMessage, GroupReadState, HiddenPersonalChat, LiveRadioParticipant, LiveRadioRoom, LiveRadioSegment, LoginApprovalRequest, MarketOrder, MarketOrderUpdate, MemoryFolder, Message, Notification, PasswordChangeHistory, PostComment, PostLike, PostShare, PostStar, PostView, Product, ProfileCard, QA_Session, Report, SavedChatMessage, SavedPost, SearchHistory, Story, StoryMemory, StoryView, TrackRequest, UserPost, UserProfile, VoiceNote, follower_following
from .storage import MongoGridFSStorage, serve_media
from .views import (
    add_comment_view,
    add_story_comment,
    add_story_to_yours,
    add_video_comment,
    account_security_view,
    api_send_profile_link,
    achievement_view,
    delete_post,
    download_story,
    block_user_view,
    dp_storage_view,
    edit_profile,
    fetch_video_comments,
    give_star_view,
    get_sticker_frames,
    group_chat_view,
    hide_personal_chat,
    get_mention_back_users_from_viewed_stories,
    get_memory_stories,
    get_story_viewers,
    information_permissions_view,
    merge_mention_back_users,
    my_market_view,
    my_orders_view,
    market_order_action,
    market_view,
    make_reel_view,
    _normalize_story_mentions,
    _can_message_user,
    hash_password,
    notify_view,
    personal_chat,
    personal_chat_setting_view,
    personal_chat_seen_status,
    personal_details,
    place_order,
    post_reel_view,
    report_list_view,
    r_g_card,
    send_story_message,
    post_star_details,
    post_likes_view,
    privacy_view,
    profile_view,
    reset_password_request_view,
    _can_access_owner_setting,
    protected_story_media,
    record_story_view,
    save_final_post,
    save_post_to_gallery,
    save_story_to_gallery,
    save_to_memories,
    delete_memory,
    device_waiting_view,
    duplicate_personal_chat_message,
    edit_personal_chat_message,
    go_off_view,
    handle_account_view,
    login_approval_status,
    login_approval_view,
    login_signup_page,
    live_search,
    share_moon_mates_api,
    share_post_direct,
    share_to_user,
    show_user_posts,
    toggle_save_post,
    switch_account_view,
    tm_enters_view,
    tm_feed_area_view,
    toggle_block,
    toggle_block_user,
    submit_report,
    send_profile_card,
    upload_media,
    upload_voice,
    sync_saved_accounts_view,
    toggle_save_chat_message,
    unhide_personal_chat,
    unblock_user_api,
    update_password,
    update_userid,
    talk_view,
    two_factor_verify_view,
    toggle_like_view,
    toggle_saved_post,
    toggle_video_like,
    toggle_follow_view,
    unsent_message_view,
    save_voice_note,
    voice_search_view,
    view_stories,
    watch_view,
    healthz_view,
    upload_story,
    your_activity_view,
    radio_view,
    start_radio_view,
    live_radio_lobby_api,
    start_live_radio_api,
    join_live_radio_api,
    leave_live_radio_api,
    live_radio_state_api,
    speak_live_radio_api,
    block_live_radio_user_api,
    finish_live_radio_api,
    post_live_radio_api,
    delete_posted_radio_api,
    join_radio_session,
    join_radio_session_feed_api,
    voice_recording_status_api,
    join_voice_recording_api,
    notification_sync_token_api,
    live_notifications_feed_api,
    respond_track_request_view,
    user_list_view,
    _is_follower,
)


class PasswordResetTests(SimpleTestCase):
    def setUp(self):
        self.user = SimpleNamespace(
            pk='profile-id',
            user_id='current-id',
            former_user_ids=['previous-id'],
            email_address='',
            email='',
            phone_number='+14155552671',
            phone='',
            reset_password_token='',
            otp_created_at=None,
            password=hash_password('old-password'),
            save=Mock(),
        )

    def _post_reset(self, action, session=None, **data):
        request = RequestFactory().post(
            '/',
            data=json.dumps({'action': action, 'user_id': 'current-id', **data}),
            content_type='application/json',
        )
        request.session = session if session is not None else {}
        return reset_password_request_view(request)

    def test_check_id_resolves_previous_id_case_insensitively(self):
        request = RequestFactory().post(
            '/',
            data=json.dumps({'action': 'check_id', 'user_id': ' PREVIOUS-ID '}),
            content_type='application/json',
        )
        request.session = {}
        with (
            patch('core.views.UserProfile.objects.filter') as filter_users,
            patch('core.views.UserProfile.objects.all', return_value=[self.user]),
        ):
            filter_users.return_value.first.return_value = None
            response = reset_password_request_view(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)['method'], 'sms')

    def test_check_id_explains_when_matching_account_has_no_recovery_contact(self):
        self.user.phone_number = ''
        request = RequestFactory().post(
            '/',
            data=json.dumps({'action': 'check_id', 'user_id': 'current-id'}),
            content_type='application/json',
        )
        request.session = {}
        with patch('core.views.UserProfile.objects.filter') as filter_users:
            filter_users.return_value.first.return_value = self.user
            response = reset_password_request_view(request)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            json.loads(response.content)['message'],
            'Account found, but no recovery email or phone is saved. Contact support.',
        )

    def test_edit_profile_does_not_clear_legacy_recovery_contacts(self):
        profile = SimpleNamespace(
            pk='profile-id',
            user_id='legacy-id',
            first_name='Reset',
            last_name='User',
            user_expectation='',
            location='',
            birthday=None,
            website_link='',
            social_handle='',
            email='',
            email_address='reset@example.com',
            phone='',
            phone_number='+14155552671',
            other_info='',
            profile_picture=None,
            profile_pic=None,
            save=Mock(),
        )
        request = RequestFactory().post(
            '/edit_profile/',
            {'user_id': 'legacy-id', 'email': '', 'phone': ''},
        )
        request.session = {'user_id': 'legacy-id'}
        with (
            patch('core.views.UserProfile.objects.get', return_value=profile),
            patch('core.views.UserProfile.objects.exclude') as exclude_users,
        ):
            exclude_users.return_value.filter.return_value.exists.return_value = False
            response = edit_profile(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(profile.email, 'reset@example.com')
        self.assertEqual(profile.email_address, 'reset@example.com')
        self.assertEqual(profile.phone, '+14155552671')
        self.assertEqual(profile.phone_number, '+14155552671')

    @override_settings(
        EMAIL_HOST_USER='',
        EMAIL_HOST_PASSWORD='',
        DEFAULT_FROM_EMAIL='',
    )
    @patch('core.views.send_mail')
    def test_email_otp_reports_missing_smtp_configuration(self, send_mail_mock):
        self.user.email_address = 'reset@example.com'
        with patch('core.views.UserProfile.objects.filter') as filter_users:
            filter_users.return_value.first.return_value = self.user
            response = self._post_reset('send_otp', method='email')

        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            json.loads(response.content)['message'],
            'Email recovery is not configured. Contact support.',
        )
        send_mail_mock.assert_not_called()

    @override_settings(
        TWILIO_ACCOUNT_SID='test-account',
        TWILIO_AUTH_TOKEN='test-token',
        TWILIO_PHONE_NUMBER=' +1 500 555-0006 ',
    )
    @patch('core.views.Client')
    def test_sms_otp_uses_configured_twilio_and_saves_code_after_send(self, twilio_client):
        with patch('core.views.UserProfile.objects.filter') as filter_users:
            filter_users.return_value.first.return_value = self.user
            response = self._post_reset('send_otp', method='sms')

        self.assertEqual(response.status_code, 200)
        twilio_client.return_value.messages.create.assert_called_once()
        message = twilio_client.return_value.messages.create.call_args.kwargs
        self.assertEqual(message['from_'], '+15005550006')
        self.assertEqual(message['to'], '+14155552671')
        self.assertRegex(self.user.reset_password_token, r'^\d{6}$')

    @override_settings(
        TWILIO_ACCOUNT_SID='test-account',
        TWILIO_AUTH_TOKEN='test-token',
        TWILIO_PHONE_NUMBER='+15005550006',
    )
    @patch('core.views.Client')
    def test_sms_otp_explains_trial_template_restriction(self, twilio_client):
        error = RuntimeError('test delivery failure')
        error.code = 572006
        error.status = 400
        twilio_client.return_value.messages.create.side_effect = error
        with patch('core.views.UserProfile.objects.filter') as filter_users:
            filter_users.return_value.first.return_value = self.user
            response = self._post_reset('send_otp', method='sms')

        self.assertEqual(response.status_code, 502)
        body = json.loads(response.content)
        self.assertEqual(body['twilio_error_code'], 572006)
        self.assertIn('cannot send custom OTP text', body['message'])
        self.assertEqual(self.user.reset_password_token, '')

    def test_password_reset_requires_verified_otp(self):
        with patch('core.views.UserProfile.objects.filter') as filter_users:
            filter_users.return_value.first.return_value = self.user
            response = self._post_reset('reset_now', new_password='new-password')

        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.user.password, hash_password('old-password'))

    def test_verified_otp_allows_reset_once(self):
        self.user.reset_password_token = '123456'
        self.user.otp_created_at = timezone.now()
        session = {}
        with (
            patch('core.views.UserProfile.objects.filter') as filter_users,
            patch('core.views.PasswordChangeHistory.objects.create'),
        ):
            filter_users.return_value.first.return_value = self.user
            verify_response = self._post_reset('verify_otp', session=session, otp='123456')
            reset_response = self._post_reset(
                'reset_now',
                session=session,
                new_password='new-password',
            )

        self.assertEqual(verify_response.status_code, 200)
        self.assertEqual(reset_response.status_code, 200)
        self.assertEqual(self.user.password, hash_password('new-password'))
        self.assertEqual(self.user.reset_password_token, '')
        self.assertNotIn('password_reset_verified_user_id', session)

    @override_settings(
        EMAIL_HOST_USER='',
        EMAIL_HOST_PASSWORD='',
        DEFAULT_FROM_EMAIL='noreply@themoon.app',
        BREVO_API_KEY='brevo-test-key',
    )
    def test_email_otp_lookup_by_email_https_delivery_and_naive_otp_timestamp(self):
        from datetime import datetime
        self.user.email_address = 'reset@example.com'

        fake_resp = Mock()
        fake_resp.status = 201
        fake_ctx = Mock()
        fake_ctx.__enter__ = Mock(return_value=fake_resp)
        fake_ctx.__exit__ = Mock(return_value=False)

        with (
            patch('core.views.UserProfile.objects.filter') as filter_users,
            patch('core.views.UserProfile.objects.all', return_value=[self.user]),
            patch('urllib.request.urlopen', return_value=fake_ctx) as urlopen_mock,
            patch('core.views.PasswordChangeHistory.objects.create'),
        ):
            filter_users.return_value.first.return_value = None

            check_req = RequestFactory().post(
                '/',
                data=json.dumps({'action': 'check_id', 'user_id': 'RESET@EXAMPLE.COM'}),
                content_type='application/json',
            )
            check_req.session = {}
            check_res = reset_password_request_view(check_req)
            self.assertEqual(check_res.status_code, 200)
            check_data = json.loads(check_res.content)
            self.assertEqual(check_data['method'], 'email')
            self.assertTrue(check_data['has_email'])
            self.assertTrue(check_data['has_sms'])

            send_res = self._post_reset('send_otp', method='email')
            self.assertEqual(send_res.status_code, 200)
            urlopen_mock.assert_called_once()
            self.assertRegex(self.user.reset_password_token, r'^\d{6}$')

            # Simulate MongoDB returning naive UTC datetime for otp_created_at
            self.user.otp_created_at = datetime.utcnow()
            session = {}
            verify_res = self._post_reset('verify_otp', session=session, otp=self.user.reset_password_token)
            self.assertEqual(verify_res.status_code, 200)
            reset_res = self._post_reset('reset_now', session=session, new_password='updated-password')
            self.assertEqual(reset_res.status_code, 200)
            self.assertEqual(self.user.password, hash_password('updated-password'))

    @override_settings(
        SMS_WEBHOOK_URL='https://sms.example.test/otp',
        TWILIO_ACCOUNT_SID='',
        TWILIO_AUTH_TOKEN='',
        TWILIO_PHONE_NUMBER='',
        TWILIO_VERIFY_SERVICE_SID='',
    )
    def test_phone_lookup_local_indian_e164_normalization_sms_webhook_and_reset_proof(self):
        phone_user = SimpleNamespace(
            pk='phone-profile-id',
            user_id='phone_hero',
            former_user_ids=[],
            email_address='undefined',
            email='hero@example.com',
            phone_number='none',
            phone='',
            owner_phone='',
            private_personal_details={'phone': '9876541619'},
            country='India',
            reset_password_token='',
            otp_created_at=None,
            password=hash_password('old-pass-123'),
            save=Mock(),
        )

        fake_resp = Mock()
        fake_resp.status = 200
        fake_resp.read.return_value = b'{"ok": true}'
        fake_ctx = Mock()
        fake_ctx.__enter__ = Mock(return_value=fake_resp)
        fake_ctx.__exit__ = Mock(return_value=False)

        with (
            patch('core.views.UserProfile.objects.filter') as filter_users,
            patch('core.views.UserProfile.objects.all', return_value=[phone_user]),
            patch('urllib.request.urlopen', return_value=fake_ctx) as urlopen_mock,
            patch('core.views.PasswordChangeHistory.objects.create'),
        ):
            filter_users.return_value.first.return_value = None

            check_req = RequestFactory().post(
                '/',
                data=json.dumps({'action': 'check_id', 'user_id': '+91 98765-41619'}),
                content_type='application/json',
            )
            check_req.session = {}
            check_res = reset_password_request_view(check_req)
            self.assertEqual(check_res.status_code, 200)
            check_data = json.loads(check_res.content)
            self.assertEqual(check_data['method'], 'sms')
            self.assertEqual(check_data['matched_by'], 'phone')
            self.assertTrue(check_data['has_email'])
            self.assertTrue(check_data['has_sms'])
            self.assertEqual(check_data['masked_phone'], '******1619')

            send_req = RequestFactory().post(
                '/',
                data=json.dumps({'action': 'send_otp', 'user_id': '9876541619', 'method': 'sms'}),
                content_type='application/json',
            )
            send_req.session = {}
            send_res = reset_password_request_view(send_req)
            self.assertEqual(send_res.status_code, 200)
            req_arg = urlopen_mock.call_args.args[0]
            sent_payload = json.loads(req_arg.data.decode('utf-8'))
            self.assertEqual(sent_payload['to'], '+919876541619')
            self.assertRegex(phone_user.reset_password_token, r'^\d{6}$')

            verify_req = RequestFactory().post(
                '/',
                data=json.dumps({'action': 'verify_otp', 'user_id': '9876541619', 'otp': phone_user.reset_password_token}),
                content_type='application/json',
            )
            verify_req.session = {}
            verify_res = reset_password_request_view(verify_req)
            self.assertEqual(verify_res.status_code, 200)
            proof = json.loads(verify_res.content)['reset_proof']

            # Simulate session cookie missing in WebView; signed reset_proof still works once
            reset_req = RequestFactory().post(
                '/',
                data=json.dumps({'action': 'reset_now', 'user_id': '9876541619', 'new_password': 'brand-new-pass', 'reset_proof': proof}),
                content_type='application/json',
            )
            reset_req.session = {}
            reset_res = reset_password_request_view(reset_req)
            self.assertEqual(reset_res.status_code, 200)
            self.assertEqual(phone_user.password, hash_password('brand-new-pass'))

            # Replay with same reset_proof must be rejected once token cleared
            replay_req = RequestFactory().post(
                '/',
                data=json.dumps({'action': 'reset_now', 'user_id': '9876541619', 'new_password': 'another-pass', 'reset_proof': proof}),
                content_type='application/json',
            )
            replay_req.session = {}
            replay_res = reset_password_request_view(replay_req)
            self.assertEqual(replay_res.status_code, 403)

    @override_settings(
        TWILIO_ACCOUNT_SID='AC_TEST',
        TWILIO_AUTH_TOKEN='TOKEN_TEST',
        TWILIO_VERIFY_SERVICE_SID='VA_TEST_SERVICE',
        TWILIO_PHONE_NUMBER='',
    )
    @patch('core.views.Client')
    def test_twilio_verify_send_and_check_flow(self, twilio_client):
        twilio_client.return_value.verify.v2.services.return_value.verification_checks.create.return_value = SimpleNamespace(
            status='approved'
        )
        with (
            patch('core.views.UserProfile.objects.filter') as filter_users,
            patch('core.views.PasswordChangeHistory.objects.create'),
        ):
            filter_users.return_value.first.return_value = self.user
            send_res = self._post_reset('send_otp', method='sms')
            self.assertEqual(send_res.status_code, 200)
            self.assertEqual(self.user.reset_password_token, '__TWILIO_VERIFY__')

            session = {}
            verify_res = self._post_reset('verify_otp', session=session, otp='654321')
            self.assertEqual(verify_res.status_code, 200)
            reset_res = self._post_reset('reset_now', session=session, new_password='verify-ok-pass')
            self.assertEqual(reset_res.status_code, 200)
            self.assertEqual(self.user.password, hash_password('verify-ok-pass'))

    @override_settings(
        EMAIL_HOST_USER='',
        EMAIL_HOST_PASSWORD='',
        EMAIL_WEBHOOK_URL='https://script.google.com/macros/s/test/exec',
    )
    def test_email_webhook_json_rejection_returns_502(self):
        self.user.email_address = 'reset@example.com'
        fake_resp = Mock()
        fake_resp.status = 200
        fake_resp.read.return_value = b'{"ok": false, "message": "Quota exceeded"}'
        fake_ctx = Mock()
        fake_ctx.__enter__ = Mock(return_value=fake_resp)
        fake_ctx.__exit__ = Mock(return_value=False)

        with (
            patch('core.views.UserProfile.objects.filter') as filter_users,
            patch('urllib.request.urlopen', return_value=fake_ctx),
        ):
            filter_users.return_value.first.return_value = self.user
            send_res = self._post_reset('send_otp', method='email')
        self.assertEqual(send_res.status_code, 502)
        self.assertEqual(self.user.reset_password_token, '')

    def test_tm_reset_template_supports_phone_resend_and_reset_proof(self):
        import pathlib
        reset_html = (pathlib.Path(settings.BASE_DIR) / 'templates' / 'core' / 'TM reset.html').read_text(encoding='utf-8')
        for marker in ('Enter your User ID, Email, or Phone', 'resendOtpBtn', 'changeAccountBtn', 'reset_proof'):
            self.assertIn(marker, reset_html)


class AnimatedStickerFrameTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def _animated_image(self, image_format):
        from io import BytesIO
        from PIL import Image

        first = Image.new('RGB', (12, 12), 'red')
        second = Image.new('RGB', (12, 12), 'blue')
        output = BytesIO()
        first.save(
            output,
            format=image_format,
            save_all=True,
            append_images=[second],
            duration=[80, 120],
            loop=0,
        )
        return output.getvalue()

    def test_sticker_endpoint_returns_frames_for_saved_and_uploaded_animations(self):
        import os
        from base64 import b64decode
        from io import BytesIO
        from PIL import Image

        with tempfile.TemporaryDirectory() as base_dir:
            with override_settings(BASE_DIR=base_dir):
                for extension, image_format, category, content_type in (
                    ('gif', 'GIF', 'gif', 'image/gif'),
                    ('webp', 'WEBP', 'emoji', 'image/webp'),
                ):
                    sticker_dir = os.path.join(base_dir, 'static', 'stickers', category)
                    os.makedirs(sticker_dir)
                    image_data = self._animated_image(image_format)
                    with open(
                        os.path.join(sticker_dir, f'loop.{extension}'),
                        'wb',
                    ) as sticker_file:
                        sticker_file.write(image_data)

                    saved_response = get_sticker_frames(self.factory.get(
                        '/get-sticker-frames/',
                        {'cat': category, 'name': f'loop.{extension}'},
                    ))
                    uploaded_response = get_sticker_frames(self.factory.post(
                        '/get-sticker-frames/',
                        {'sticker_file': SimpleUploadedFile(
                            f'local.{extension}',
                            image_data,
                            content_type=content_type,
                        )},
                    ))

                    for response in (saved_response, uploaded_response):
                        self.assertEqual(response.status_code, 200)
                        frames = json.loads(response.content)['frames']
                        self.assertEqual(len(frames), 2)
                        self.assertTrue(all(
                            frame['image'].startswith('data:image/png;base64,')
                            for frame in frames
                        ))
                        decoded_frames = [
                            Image.open(BytesIO(b64decode(frame['image'].split(',', 1)[1])))
                            for frame in frames
                        ]
                        self.assertNotEqual(
                            decoded_frames[0].convert('RGB').getpixel((0, 0)),
                            decoded_frames[1].convert('RGB').getpixel((0, 0)),
                        )
                    self.assertTrue(all(
                        frame['duration'] > 0
                        for frame in json.loads(saved_response.content)['frames']
                    ))

    def test_sticker_endpoint_rejects_unsafe_paths_and_non_animated_images(self):
        import os

        with tempfile.TemporaryDirectory() as base_dir:
            sticker_dir = os.path.join(base_dir, 'static', 'stickers', 'gif')
            os.makedirs(sticker_dir)
            from PIL import Image
            Image.new('RGB', (12, 12), 'red').save(
                os.path.join(sticker_dir, 'still.gif'),
                format='GIF',
            )
            with override_settings(BASE_DIR=base_dir):
                unsafe_response = get_sticker_frames(self.factory.get(
                    '/get-sticker-frames/',
                    {'cat': 'gif', 'name': '..\\outside.gif'},
                ))
                still_response = get_sticker_frames(self.factory.get(
                    '/get-sticker-frames/',
                    {'cat': 'gif', 'name': 'still.gif'},
                ))

        self.assertEqual(unsafe_response.status_code, 404)
        self.assertEqual(still_response.status_code, 400)


class DeletePostEndpointTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.url = reverse('delete_post')

    def _post_request(self, post_id, user_id='author'):
        request = self.factory.post(
            self.url,
            data=json.dumps({'post_id': post_id}),
            content_type='application/json',
        )
        request.session = {}
        if user_id:
            request.session['user_id'] = user_id
        return request

    def test_delete_post_uses_authenticated_author_and_deletes_post(self):
        post_id = '0123456789abcdef01234567'
        post = Mock()
        with patch.object(UserPost.objects, 'get', return_value=post) as get_post:
            response = delete_post(self._post_request(post_id))

        self.assertEqual(response.status_code, 200)
        get_post.assert_called_once()
        self.assertEqual(
            get_post.call_args.kwargs['author__user_id'],
            'author',
        )
        post.delete.assert_called_once()

    def test_delete_post_rejects_anonymous_and_invalid_requests(self):
        anonymous_response = delete_post(
            self._post_request('0123456789abcdef01234567', user_id=None),
        )
        invalid_id_response = delete_post(self._post_request('not-an-object-id'))

        self.assertEqual(anonymous_response.status_code, 401)
        self.assertEqual(invalid_id_response.status_code, 400)


class PrivacyAccessTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.viewer = self._create_user('viewer')
        self.owner = self._create_user('owner')

    def _create_user(self, user_id):
        return UserProfile.objects.create(
            first_name=user_id.title(),
            last_name='User',
            user_id=user_id,
            password='test',
            contact_method='email',
            gender='other',
            address_line_1='x',
            city='y',
            zip_code='00000',
            country='z',
        )

    def test_privacy_audience_choices_are_enforced(self):
        self.owner.who_can_story = 'no_one'
        self.owner.save()
        self.assertFalse(
            _can_access_owner_setting(self.viewer, self.owner, 'who_can_story'),
        )

        self.owner.who_can_story = 'all_over'
        self.owner.save()
        self.assertTrue(
            _can_access_owner_setting(self.viewer, self.owner, 'who_can_story'),
        )
        self.owner.who_can_story = 'trackers'
        self.owner.save()
        self.assertFalse(
            _can_access_owner_setting(self.viewer, self.owner, 'who_can_story'),
        )
        follower_following.objects.create(
            follower_id=self.viewer.user_id,
            following_id=self.owner.user_id,
        )
        self.assertTrue(
            _can_access_owner_setting(self.viewer, self.owner, 'who_can_story'),
        )

    def test_message_audience_choices_use_owners_following_list(self):
        self.owner.who_can_message = 'no_one'
        self.owner.save()
        self.assertFalse(_can_message_user(self.viewer, self.owner))

        self.owner.who_can_message = 'all_over'
        self.owner.is_private = True
        self.owner.save()
        self.assertTrue(_can_message_user(self.viewer, self.owner))

        self.owner.who_can_message = 'trackers'
        self.owner.save()
        follower_following.objects.create(
            follower_id=self.viewer.user_id,
            following_id=self.owner.user_id,
        )
        self.assertFalse(_can_message_user(self.viewer, self.owner))
        follower_following.objects.create(
            follower_id=self.owner.user_id,
            following_id=self.viewer.user_id,
        )
        self.assertTrue(_can_message_user(self.viewer, self.owner))

        BlockList.objects.create(blocker=self.owner, blocked=self.viewer)
        self.assertFalse(_can_message_user(self.viewer, self.owner))

    def test_privacy_page_saves_and_displays_who_can_message(self):
        save_request = self.factory.post(
            reverse('privacy'),
            {'who_can_message': 'trackers'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        save_request.session = {'user_id': self.owner.user_id}

        save_response = privacy_view(save_request)
        self.owner.refresh_from_db()
        page_request = self.factory.get(reverse('privacy'))
        page_request.session = {'user_id': self.owner.user_id}
        page_response = privacy_view(page_request)

        self.assertEqual(save_response.status_code, 200)
        self.assertEqual(self.owner.who_can_message, 'trackers')
        self.assertContains(page_response, 'Who can message you?')
        self.assertContains(page_response, 'People in your following list')

    def test_personal_chat_rejects_messages_when_recipient_selects_nobody(self):
        self.owner.who_can_message = 'no_one'
        self.owner.save()
        request = self.factory.post(
            reverse('personal_chat', args=[self.owner.user_id]),
            {'message': 'Please let me message you'},
        )
        request.session = {'user_id': self.viewer.user_id}

        response = personal_chat(request, self.owner.user_id)

        self.assertEqual(response.status_code, 403)
        self.assertFalse(Message.objects.filter(sender=self.viewer, receiver=self.owner).exists())
        page_request = self.factory.get(
            reverse('personal_chat', args=[self.owner.user_id]),
        )
        page_request.session = {'user_id': self.viewer.user_id}
        page_response = personal_chat(page_request, self.owner.user_id)
        self.assertContains(page_response, 'Messaging unavailable by this user')
        self.assertNotContains(page_response, 'id="chatForm"')

    def test_chat_media_and_voice_endpoints_enforce_message_privacy(self):
        self.owner.who_can_message = 'no_one'
        self.owner.save()
        media_request = self.factory.post(
            '/upload-media/',
            {
                'receiver_id': self.owner.user_id,
                'post_media': SimpleUploadedFile('blocked.jpg', b'image'),
            },
        )
        media_request.session = {'user_id': self.viewer.user_id}
        media_response = upload_media(media_request)

        voice_request = self.factory.post(
            reverse('upload_voice'),
            {
                'receiver_id': self.owner.user_id,
                'voice_note': SimpleUploadedFile('blocked.webm', b'audio', content_type='audio/webm'),
            },
        )
        voice_request.session = {'user_id': self.viewer.user_id}
        voice_response = upload_voice(voice_request)

        self.assertEqual(media_response.status_code, 403)
        self.assertEqual(voice_response.status_code, 403)
        self.assertFalse(Message.objects.filter(sender=self.viewer, receiver=self.owner).exists())

    def test_profile_and_post_shares_respect_message_privacy(self):
        self.owner.who_can_message = 'no_one'
        self.owner.save()
        post = UserPost.objects.create(author=self.viewer, post_caption='A shareable post')

        profile_share_request = self.factory.post(
            reverse('api_send_link'),
            data=json.dumps({
                'receiver_id': self.owner.user_id,
                'link': f'/tm_profile/{self.viewer.user_id}/',
            }),
            content_type='application/json',
        )
        profile_share_request.session = {'user_id': self.viewer.user_id}
        profile_share_response = api_send_profile_link(profile_share_request)

        post_share_request = self.factory.post(
            reverse('share_post'),
            data=json.dumps({
                'receiver_id': self.owner.user_id,
                'post_id': str(post.id),
            }),
            content_type='application/json',
        )
        post_share_request.session = {'user_id': self.viewer.user_id}
        post_share_response = share_post_direct(post_share_request)

        self.assertEqual(profile_share_response.status_code, 403)
        self.assertEqual(post_share_response.status_code, 403)
        self.assertFalse(Message.objects.filter(sender=self.viewer, receiver=self.owner).exists())

    def test_feed_post_can_be_saved_and_unsaved_in_your_activity(self):
        post = UserPost.objects.create(author=self.owner, post_caption='Save this post')
        save_request = self.factory.post(
            reverse('toggle_saved_post'),
            data=json.dumps({'post_id': str(post.id)}),
            content_type='application/json',
        )
        save_request.session = {'user_id': self.viewer.user_id}

        save_response = toggle_saved_post(save_request)

        self.assertEqual(save_response.status_code, 200)
        self.assertEqual(json.loads(save_response.content)['is_saved'], True)
        self.assertTrue(SavedPost.objects.filter(user=self.viewer, post=post).exists())
        share_recipient = self._create_user('share-recipient')
        follower_following.objects.create(
            follower_id=self.viewer.user_id,
            following_id=share_recipient.user_id,
        )

        feed_request = self.factory.get(
            reverse('tm_feed_area'),
            {'post_id': str(post.id)},
        )
        feed_request.session = {'user_id': self.viewer.user_id}
        feed_response = tm_feed_area_view(feed_request)
        self.assertContains(feed_response, f'id="save-post-{post.id}"')
        self.assertContains(feed_response, 'aria-pressed="true"')

        activity_request = self.factory.get(reverse('y_activity'))
        activity_request.session = {'user_id': self.viewer.user_id}
        activity_response = your_activity_view(activity_request)
        self.assertContains(activity_response, "Saved @owner's post")
        self.assertContains(
            activity_response,
            f"{reverse('show_user_posts', args=[self.owner.user_id])}?post_id={post.id}",
        )

        UserPost.objects.create(author=self.viewer, post_caption='Another feed post')
        selected_feed_request = self.factory.get(
            reverse('tm_feed_area'),
            {'post_id': str(post.id)},
        )
        selected_feed_request.session = {'user_id': self.viewer.user_id}
        selected_feed_response = tm_feed_area_view(selected_feed_request)
        selected_post_position = selected_feed_response.content.index(b'Save this post')
        other_post_position = selected_feed_response.content.index(b'Another feed post')
        self.assertLess(selected_post_position, other_post_position)
        self.assertContains(
            selected_feed_response,
            f'id="feed-post-{post.id}"',
        )
        self.assertContains(
            selected_feed_response,
            f'data-post-id="{post.id}"',
        )
        self.assertContains(
            selected_feed_response,
            f"onclick=\"sendDirectShare(this, '{share_recipient.user_id}')\"",
        )

        share_request = self.factory.post(
            reverse('share_post'),
            data=json.dumps({
                'post_id': str(post.id),
                'receiver_id': share_recipient.user_id,
            }),
            content_type='application/json',
        )
        share_request.session = {'user_id': self.viewer.user_id}
        share_response = share_post_direct(share_request)
        self.assertEqual(share_response.status_code, 200)
        self.assertTrue(PostShare.objects.filter(
            post=post,
            shared_by=self.viewer,
            shared_to=share_recipient,
        ).exists())
        self.assertTrue(Message.objects.filter(
            sender=self.viewer,
            receiver=share_recipient,
            body=f'moon-post:{post.id}',
        ).exists())

        unsave_request = self.factory.post(
            reverse('toggle_saved_post'),
            data=json.dumps({'post_id': str(post.id)}),
            content_type='application/json',
        )
        unsave_request.session = {'user_id': self.viewer.user_id}
        unsave_response = toggle_saved_post(unsave_request)

        self.assertEqual(unsave_response.status_code, 200)
        self.assertEqual(json.loads(unsave_response.content)['is_saved'], False)
        self.assertFalse(SavedPost.objects.filter(user=self.viewer, post=post).exists())

    def test_feed_post_author_avatar_links_to_that_authors_profile(self):
        UserPost.objects.create(author=self.owner, post_caption='Author profile link')
        follower_following.objects.create(
            follower_id=self.viewer.user_id,
            following_id=self.owner.user_id,
        )
        request = self.factory.get(reverse('tm_feed_area'))
        request.session = {'user_id': self.viewer.user_id}

        response = tm_feed_area_view(request)

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            f"onclick=\"location.href='{reverse('tm_profile', args=[self.owner.user_id])}'\"",
        )
        self.assertNotContains(
            response,
            f"onclick=\"location.href='/tm_profile/?u_id={self.owner.user_id}'\"",
        )

    def test_post_cannot_be_saved_when_viewer_cannot_read_it(self):
        self.owner.who_can_read = 'no_one'
        self.owner.save()
        post = UserPost.objects.create(author=self.owner)
        request = self.factory.post(
            reverse('toggle_saved_post'),
            data=json.dumps({'post_id': str(post.id)}),
            content_type='application/json',
        )
        request.session = {'user_id': self.viewer.user_id}

        response = toggle_saved_post(request)

        self.assertEqual(response.status_code, 403)
        self.assertFalse(SavedPost.objects.filter(user=self.viewer, post=post).exists())

    def test_selected_user_post_link_opens_at_selected_post_and_keeps_neighbors_scrollable(self):
        selected_post = UserPost.objects.create(
            author=self.owner,
            post_caption='Selected activity post',
        )
        UserPost.objects.create(
            author=self.owner,
            post_caption='Another post by this user',
        )
        request = self.factory.get(
            reverse('show_user_posts', args=[self.owner.user_id]),
            {'post_id': str(selected_post.id)},
        )
        request.session = {'user_id': self.viewer.user_id}

        response = show_user_posts(request, self.owner.user_id)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Selected activity post')
        self.assertContains(response, 'Another post by this user')
        self.assertContains(response, f"const selectedPostId = '{selected_post.id}'")
        self.assertContains(response, "scrollIntoView({ behavior: 'smooth', block: 'start' })")
        self.assertContains(response, '@keyframes heartLikePop')
        self.assertContains(response, '@keyframes heartUnlikePop')
        self.assertContains(response, 'createBalloonRain(mediaArea)')

    def test_show_post_share_button_shares_inside_moon_orbit(self):
        post = UserPost.objects.create(author=self.owner)
        request = self.factory.get(reverse('show_user_posts', args=[self.owner.user_id]))
        request.session = {'user_id': self.viewer.user_id}

        response = show_user_posts(request, self.owner.user_id)

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            f"aria-label=\"Share within Moon Orbit\" onclick=\"openSheet('share-{post.id}')\"",
        )
        self.assertContains(response, 'Share within Moon Orbit')
        self.assertNotContains(response, 'Choose an app')

    def test_unknown_selected_user_post_does_not_show_another_post(self):
        UserPost.objects.create(
            author=self.owner,
            post_caption='Different post',
        )
        request = self.factory.get(
            reverse('show_user_posts', args=[self.owner.user_id]),
            {'post_id': 'a' * 24},
        )
        request.session = {'user_id': self.viewer.user_id}

        with self.assertRaises(Http404):
            show_user_posts(request, self.owner.user_id)

    def test_profile_pick_a_chat_links_to_viewed_users_personal_chat(self):
        request = self.factory.get(reverse('tm_profile', args=[self.owner.user_id]))
        request.session = {'user_id': self.viewer.user_id}

        response = profile_view(request, self.owner.user_id)

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            reverse('personal_chat', args=[self.owner.user_id]),
        )

    def test_profile_hides_pick_a_chat_until_allowed_or_a_chat_exists(self):
        self.owner.who_can_message = 'no_one'
        self.owner.save()
        request = self.factory.get(reverse('tm_profile', args=[self.owner.user_id]))
        request.session = {'user_id': self.viewer.user_id}

        first_visit_response = profile_view(request, self.owner.user_id)

        self.assertEqual(first_visit_response.status_code, 200)
        self.assertNotContains(first_visit_response, 'Pick a Chat')

        Message.objects.create(
            sender=self.viewer,
            receiver=self.owner,
            body='An older conversation',
        )
        existing_chat_response = profile_view(request, self.owner.user_id)

        self.assertEqual(existing_chat_response.status_code, 200)
        self.assertContains(existing_chat_response, 'Pick a Chat')

    def test_profile_shows_pick_a_chat_when_recipient_allows_new_messages(self):
        self.owner.who_can_message = 'all_over'
        self.owner.save()
        request = self.factory.get(reverse('tm_profile', args=[self.owner.user_id]))
        request.session = {'user_id': self.viewer.user_id}

        response = profile_view(request, self.owner.user_id)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Pick a Chat')

    def test_meet_me_is_hidden_for_visitors_without_platform_link(self):
        request = self.factory.get(reverse('tm_profile', args=[self.owner.user_id]))
        request.session = {'user_id': self.viewer.user_id}

        response = profile_view(request, self.owner.user_id)

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Meet Me At')

    def test_meet_me_shows_for_visitors_when_profile_has_platform_link(self):
        self.owner.website_link = 'https://example.com/my-platform'
        self.owner.save()
        request = self.factory.get(reverse('tm_profile', args=[self.owner.user_id]))
        request.session = {'user_id': self.viewer.user_id}

        response = profile_view(request, self.owner.user_id)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Meet Me At')
        self.assertContains(response, 'https://example.com/my-platform')

    def test_own_meet_me_keeps_add_link_prompt_when_link_is_missing(self):
        request = self.factory.get(reverse('my_profile'))
        request.session = {'user_id': self.owner.user_id}

        response = profile_view(request)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Meet Me At')
        self.assertContains(response, 'Touch to add link')

    def test_private_and_blocked_accounts_restrict_everyone_choice(self):
        self.owner.is_private = True
        self.owner.who_can_read = 'all_over'
        self.owner.save()
        self.assertFalse(
            _can_access_owner_setting(self.viewer, self.owner, 'who_can_read'),
        )

        # Confirmed one-way follower CAN view private owner's content without mutual follow-back
        follower_following.objects.create(
            follower_id=self.viewer.user_id,
            following_id=self.owner.user_id,
        )
        self.assertTrue(
            _can_access_owner_setting(self.viewer, self.owner, 'who_can_read'),
        )
        # Blocked accounts remain denied even when following
        self.owner.blocked_users.add(self.viewer)
        self.assertFalse(
            _can_access_owner_setting(self.viewer, self.owner, 'who_can_read'),
        )

    def test_account_center_personal_details_are_read_only(self):
        request = self.factory.post(
            reverse('personal_details'),
            {
                'first_name': 'Updated',
                'last_name': 'Profile',
                'user_id': 'owner-updated',
                'gender': 'other',
                'email': 'updated@example.com',
                'phone': '5551234',
                'contact_method': 'email',
                'dob': '1995-04-03',
                'user_expectation': 'Updated bio',
                'address_line_1': '12 Moon Road',
                'city': 'Luna',
                'zip_code': '12345',
                'country': 'Moonland',
                'location': 'North side',
                'website_link': 'https://example.com',
                'social_handle': '@updated',
                'other_info': 'Additional details',
            },
        )
        request.session = {'user_id': self.owner.user_id}

        response = personal_details(request)

        self.owner.refresh_from_db()
        self.assertEqual(response.status_code, 405)
        self.assertEqual(self.owner.user_id, 'owner')
        self.assertEqual(request.session['user_id'], 'owner')
        self.assertEqual(self.owner.first_name, 'Owner')
        self.assertIsNone(self.owner.email_address)
        self.assertIsNone(self.owner.phone_number)
        self.assertIsNone(self.owner.dob)
        self.assertEqual(self.owner.address_line_1, 'x')
        self.assertIsNone(self.owner.website_link)
        self.assertEqual(self.owner.private_personal_details, {})

    def test_account_center_personal_details_rejects_all_post_updates(self):
        request = self.factory.post(
            reverse('personal_details'),
            {
                'first_name': 'Should Not Save',
                'last_name': 'User',
                'user_id': 'owner',
                'email': 'not-an-email',
                'website_link': '',
                'dob': '',
            },
        )
        request.session = {'user_id': self.owner.user_id}

        response = personal_details(request)

        self.owner.refresh_from_db()
        self.assertEqual(response.status_code, 405)
        self.assertEqual(self.owner.first_name, 'Owner')
        self.assertEqual(self.owner.private_personal_details, {})

    def test_personal_details_get_shows_only_filled_values_as_read_only(self):
        self.owner.email_address = 'owner@example.com'
        self.owner.phone_number = '5559876'
        self.owner.dob = timezone.datetime(1994, 2, 3).date()
        self.owner.city = 'Luna City'
        self.owner.save()
        request = self.factory.get(reverse('personal_details'))
        request.session = {'user_id': self.owner.user_id}

        response = personal_details(request)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'owner@example.com')
        self.assertContains(response, '5559876')
        self.assertContains(response, '1994-02-03')
        self.assertContains(response, 'Luna City')
        self.assertContains(response, '@owner')
        self.assertNotContains(response, 'name="user_id"')
        self.assertNotContains(response, '<input')
        self.assertNotContains(response, '<textarea')
        self.assertNotContains(response, 'Update details')

    def test_personal_details_hides_empty_fields(self):
        self.owner.contact_method = ''
        self.owner.zip_code = ''
        self.owner.website_link = ''
        self.owner.save()
        request = self.factory.get(reverse('personal_details'))
        request.session = {'user_id': self.owner.user_id}

        response = personal_details(request)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '@owner')
        self.assertNotContains(response, 'Preferred contact method')
        self.assertNotContains(response, 'ZIP / postal code')
        self.assertNotContains(response, 'Website')

    def test_password_security_page_never_displays_password_or_answer(self):
        self.owner.password = 'stored-password-hash'
        self.owner.security_question = 'What is your favorite moon?'
        self.owner.security_answer = 'secret-answer'
        self.owner.two_factor_auth = True
        self.owner.save()
        PasswordChangeHistory.objects.create(user=self.owner)
        request = self.factory.get(reverse('security_orbit'))
        request.session = {'user_id': self.owner.user_id}

        response = account_security_view(request)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'A password is set')
        self.assertContains(response, 'What is your favorite moon?')
        self.assertContains(response, 'Enabled')
        self.assertContains(response, 'Previous password changes')
        self.assertContains(response, 'Password changed on')
        self.assertNotContains(response, 'stored-password-hash')
        self.assertNotContains(response, 'secret-answer')

    def test_information_permissions_shows_saved_choices_and_only_own_login_devices(self):
        self.owner.who_can_story = 'trackers'
        self.owner.who_can_comment = 'no_one'
        self.owner.custom_selected_users = [self.viewer.user_id]
        self.owner.save()
        own_device = LoginApprovalRequest.objects.create(
            user=self.owner,
            device_info='Android phone browser',
            status='approved',
            expires_at=timezone.now() + timedelta(minutes=10),
            responded_at=timezone.now(),
        )
        LoginApprovalRequest.objects.create(
            user=self.viewer,
            device_info='Other account private device',
            status='approved',
            expires_at=timezone.now() + timedelta(minutes=10),
        )
        request = self.factory.get(reverse('your_info'))
        request.session = {'user_id': self.owner.user_id}

        response = information_permissions_view(request)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Followers')
        self.assertContains(response, 'Nobody')
        self.assertContains(response, f'@{self.viewer.user_id}')
        self.assertContains(response, 'Android phone browser')
        self.assertContains(response, 'approved')
        self.assertContains(response, 'Not recorded')
        self.assertNotContains(response, 'Other account private device')

    def test_information_permissions_requires_signed_in_user(self):
        request = self.factory.get(reverse('your_info'))
        request.session = {}

        response = information_permissions_view(request)

        self.assertEqual(response.status_code, 302)

    def test_private_posts_require_confirmed_tracker(self):
        self.owner.is_private = True
        self.owner.save()
        post = UserPost.objects.create(
            author=self.owner,
            post_caption='Private post content',
        )
        TrackRequest.objects.create(
            requester_id=self.viewer.user_id,
            target_id=self.owner.user_id,
        )
        request = self.factory.get(
            reverse('show_user_posts', args=[self.owner.user_id]),
        )
        request.session = {'user_id': self.viewer.user_id}

        pending_response = show_user_posts(request, self.owner.user_id)
        follower_following.objects.create(
            follower_id=self.viewer.user_id,
            following_id=self.owner.user_id,
        )
        approved_response = show_user_posts(request, self.owner.user_id)

        self.assertEqual(pending_response.status_code, 302)
        self.assertEqual(approved_response.status_code, 200)
        self.assertContains(approved_response, post.post_caption)

    def test_edit_profile_updates_saved_account_identity_and_references(self):
        follower_following.objects.create(
            follower_id=self.viewer.user_id,
            following_id=self.owner.user_id,
        )
        notification = Notification.objects.create(
            user_id=self.viewer.user_id,
            sender_id=self.owner.user_id,
            display_id=self.owner.user_id,
            notification_type='FOLLOW_ALERT',
            message='@owner started following you!',
        )
        story = Story.objects.create(
            author=self.owner,
            story_media=SimpleUploadedFile('renamed-user-story.jpg', b'story'),
            media_type='image',
            mentions=[self.owner.user_id],
        )
        StoryView.objects.create(story=story, viewer_id=self.owner.user_id)
        search = SearchHistory.objects.create(
            user=self.viewer,
            searched_user_id=self.owner.user_id,
        )
        request = self.factory.post(
            reverse('edit_profile'),
            {
                'user_id': 'owner-renamed',
                'first_name': 'Updated',
                'bio': 'Updated bio',
            },
        )
        request.session = {'user_id': self.owner.user_id}

        response = edit_profile(request)

        self.owner.refresh_from_db()
        notification.refresh_from_db()
        story.refresh_from_db()
        search.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        result = json.loads(response.content)
        self.assertEqual(result['old_user_id'], 'owner')
        self.assertEqual(result['user_id'], 'owner-renamed')
        self.assertEqual(request.session['user_id'], 'owner-renamed')
        self.assertEqual(self.owner.first_name, 'Updated')
        self.assertTrue(follower_following.objects.filter(
            follower_id=self.viewer.user_id,
            following_id='owner-renamed',
        ).exists())
        self.assertEqual(notification.sender_id, 'owner-renamed')
        self.assertEqual(notification.display_id, 'owner-renamed')
        self.assertIn('owner-renamed', notification.message)
        self.assertIn('owner', self.owner.former_user_ids)
        self.assertEqual(json.loads(response.content)['full_name'], 'Updated User')
        self.assertEqual(story.mentions, ['owner-renamed'])
        self.assertTrue(StoryView.objects.filter(
            story=story,
            viewer_id='owner-renamed',
        ).exists())
        self.assertEqual(search.searched_user_id, 'owner-renamed')
        search_request = self.factory.get(
            reverse('live_search'),
            {'q': 'owner-renamed'},
        )
        search_request.session = {'user_id': self.viewer.user_id}
        search_response = live_search(search_request)
        search_results = json.loads(search_response.content)['results']
        self.assertEqual(search_results[0]['user_id'], 'owner-renamed')
        self.assertEqual(search_results[0]['full_name'], 'Updated User')

    def test_saved_account_refresh_resolves_old_ids_to_current_full_profile(self):
        self.owner.former_user_ids = ['owner-previous']
        self.owner.user_id = 'owner-current'
        self.owner.first_name = 'Current'
        self.owner.last_name = 'Name'
        self.owner.save()
        request = self.factory.post(
            reverse('sync_saved_accounts'),
            data=json.dumps({
                'user_ids': ['owner-previous', 'owner-current', 'missing-id'],
            }),
            content_type='application/json',
        )

        response = sync_saved_accounts_view(request)

        self.assertEqual(response.status_code, 200)
        accounts = json.loads(response.content)['accounts']
        self.assertEqual(len(accounts), 2)
        self.assertEqual(accounts[0]['user_id'], 'owner-current')
        self.assertEqual(accounts[0]['full_name'], 'Current Name')
        self.assertEqual(accounts[0]['previous_user_id'], 'owner-previous')
        self.assertEqual(accounts[1]['user_id'], 'owner-current')

    def test_edit_profile_rejects_an_existing_username(self):
        request = self.factory.post(
            reverse('edit_profile'),
            {'user_id': self.viewer.user_id, 'first_name': 'Owner'},
        )
        request.session = {'user_id': self.owner.user_id}

        response = edit_profile(request)

        self.assertEqual(response.status_code, 400)
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.user_id, 'owner')

    def test_change_page_user_id_update_persists_and_updates_references(self):
        follower_following.objects.create(
            follower_id=self.viewer.user_id,
            following_id=self.owner.user_id,
        )
        notification = Notification.objects.create(
            user_id=self.viewer.user_id,
            sender_id=self.owner.user_id,
            display_id=self.owner.user_id,
            notification_type='FOLLOW_ALERT',
            message='@owner started following you!',
        )
        request = self.factory.post(
            reverse('update_userid'),
            data=json.dumps({'new_user_id': 'owner-renamed'}),
            content_type='application/json',
        )
        request.session = {'user_id': self.owner.user_id}

        response = update_userid(request)

        self.owner.refresh_from_db()
        notification.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.owner.user_id, 'owner-renamed')
        self.assertEqual(request.session['user_id'], 'owner-renamed')
        self.assertEqual(notification.sender_id, 'owner-renamed')
        self.assertTrue(follower_following.objects.filter(
            follower_id=self.viewer.user_id,
            following_id='owner-renamed',
        ).exists())

    def test_change_page_rejects_duplicate_user_id_and_updates_password_hash(self):
        duplicate_request = self.factory.post(
            reverse('update_userid'),
            data=json.dumps({'new_user_id': self.viewer.user_id}),
            content_type='application/json',
        )
        duplicate_request.session = {'user_id': self.owner.user_id}
        duplicate_response = update_userid(duplicate_request)
        self.assertEqual(duplicate_response.status_code, 400)
        self.assertEqual(self.owner.user_id, 'owner')

        self.owner.password = hash_password('old-password')
        self.owner.save(update_fields=['password'])
        incorrect_password_request = self.factory.post(
            reverse('update_password'),
            data=json.dumps({
                'old_password': 'incorrect-password',
                'new_password': 'new-password-123',
            }),
            content_type='application/json',
        )
        incorrect_password_request.session = {'user_id': self.owner.user_id}
        incorrect_password_response = update_password(incorrect_password_request)
        self.assertEqual(incorrect_password_response.status_code, 400)
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.password, hash_password('old-password'))

        password_request = self.factory.post(
            reverse('update_password'),
            data=json.dumps({
                'old_password': 'old-password',
                'new_password': 'new-password-123',
            }),
            content_type='application/json',
        )
        password_request.session = {'user_id': self.owner.user_id}
        password_response = update_password(password_request)

        self.owner.refresh_from_db()
        self.assertEqual(password_response.status_code, 200)
        self.assertEqual(self.owner.password, hash_password('new-password-123'))
        self.assertEqual(
            PasswordChangeHistory.objects.filter(user=self.owner).count(),
            1,
        )

    def test_edit_profile_stores_previous_profile_picture_in_dp_storage(self):
        follower_following.objects.create(
            follower_id=self.viewer.user_id,
            following_id=self.owner.user_id,
        )
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                self.owner.profile_picture = SimpleUploadedFile(
                    'old-dp.jpg',
                    b'old profile picture',
                    content_type='image/jpeg',
                )
                self.owner.save()
                request = self.factory.post(
                    reverse('edit_profile'),
                    {
                        'user_id': self.owner.user_id,
                        'first_name': self.owner.first_name,
                        'profile_pic': SimpleUploadedFile(
                            'new-dp.jpg',
                            b'new profile picture',
                            content_type='image/jpeg',
                        ),
                    },
                )
                request.session = {'user_id': self.owner.user_id}

                response = edit_profile(request)

                history = DPHistory.objects.get(user=self.owner)
                storage_request = self.factory.get(reverse('dp_storage'))
                storage_request.session = {'user_id': self.owner.user_id}
                storage_response = dp_storage_view(storage_request)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(storage_response.status_code, 200)
                self.assertContains(storage_response, history.image.url)
                self.assertTrue(Notification.objects.filter(
                    user_id=self.viewer.user_id,
                    display_id=self.owner.user_id,
                    notification_type='PROFILE_PICTURE',
                ).exists())
                with history.image.open('rb') as saved_image:
                    self.assertEqual(saved_image.read(), b'old profile picture')

    def test_profile_report_is_saved_and_shown_in_report_id_box(self):
        report_request = self.factory.post(
            reverse('submit_report'),
            data=json.dumps({
                'receiver_id': self.owner.user_id,
                'reason': 'Impersonation',
            }),
            content_type='application/json',
        )
        report_request.session = {'user_id': self.viewer.user_id}

        response = submit_report(report_request)
        report = Report.objects.get(reporter=self.viewer, reported_user=self.owner)
        list_request = self.factory.get(reverse('report_list_view'))
        list_request.session = {'user_id': self.viewer.user_id}
        list_response = report_list_view(list_request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(report.reason, 'Impersonation')
        self.assertEqual(list_response.status_code, 200)
        self.assertContains(list_response, f'@{self.owner.user_id}')
        self.assertContains(list_response, 'Impersonation')

    def test_profile_card_is_saved_for_recipient_and_shown_in_card_inbox(self):
        send_request = self.factory.post(
            reverse('send_profile_card'),
            data=json.dumps({
                'receiver_id': self.owner.user_id,
                'card_type': ProfileCard.GREEN,
                'reason': 'Great work helping the community!',
            }),
            content_type='application/json',
        )
        send_request.session = {'user_id': self.viewer.user_id}

        send_response = send_profile_card(send_request)
        card = ProfileCard.objects.get(sender=self.viewer, recipient=self.owner)
        ProfileCard.objects.create(
            sender=self.viewer,
            recipient=self.owner,
            card_type=ProfileCard.RED,
            reason='Please respect other users.',
            consequences='Developer-only consequence text.',
        )
        ProfileCard.objects.create(
            sender=self.owner,
            recipient=self.viewer,
            card_type=ProfileCard.RED,
            reason='A sent warning card.',
        )
        inbox_request = self.factory.get(reverse('r-g-card'))
        inbox_request.session = {'user_id': self.owner.user_id}
        inbox_response = r_g_card(inbox_request)
        sender_inbox_request = self.factory.get(reverse('r-g-card'))
        sender_inbox_request.session = {'user_id': self.viewer.user_id}
        sender_inbox_response = r_g_card(sender_inbox_request)

        self.assertEqual(send_response.status_code, 200)
        self.assertEqual(card.card_type, ProfileCard.GREEN)
        self.assertEqual(card.reason, 'Great work helping the community!')
        self.assertEqual(card.consequences, '')
        self.assertEqual(inbox_response.status_code, 200)
        self.assertContains(inbox_response, 'Congratulations!')
        self.assertContains(inbox_response, 'Red Warning')
        self.assertContains(inbox_response, 'Great work helping the community!')
        self.assertContains(inbox_response, 'Please respect other users.')
        self.assertContains(inbox_response, 'Consequences')
        self.assertContains(inbox_response, 'Developer-only consequence text.')
        self.assertContains(inbox_response, f'@{self.viewer.user_id}')
        self.assertContains(inbox_response, 'Orbit sent you')
        self.assertContains(inbox_response, 'You sent')
        self.assertContains(inbox_response, 'A sent warning card.')
        self.assertContains(inbox_response, f'@{self.viewer.user_id}')
        self.assertContains(sender_inbox_response, 'A sent warning card.')
        self.assertContains(sender_inbox_response, f'@{self.owner.user_id}')

    def test_profile_card_rejects_empty_reason_self_send_and_blocked_users(self):
        empty_reason_request = self.factory.post(
            reverse('send_profile_card'),
            data=json.dumps({
                'receiver_id': self.owner.user_id,
                'card_type': ProfileCard.RED,
                'reason': '   ',
            }),
            content_type='application/json',
        )
        empty_reason_request.session = {'user_id': self.viewer.user_id}
        empty_reason_response = send_profile_card(empty_reason_request)

        self_request = self.factory.post(
            reverse('send_profile_card'),
            data=json.dumps({
                'receiver_id': self.viewer.user_id,
                'card_type': ProfileCard.RED,
                'reason': 'Cannot send to self',
            }),
            content_type='application/json',
        )
        self_request.session = {'user_id': self.viewer.user_id}
        self_response = send_profile_card(self_request)

        BlockList.objects.create(blocker=self.owner, blocked=self.viewer)
        blocked_request = self.factory.post(
            reverse('send_profile_card'),
            data=json.dumps({
                'receiver_id': self.owner.user_id,
                'card_type': ProfileCard.RED,
                'reason': 'Blocked',
            }),
            content_type='application/json',
        )
        blocked_request.session = {'user_id': self.viewer.user_id}
        blocked_response = send_profile_card(blocked_request)

        self.assertEqual(empty_reason_response.status_code, 400)
        self.assertEqual(self_response.status_code, 400)
        self.assertEqual(blocked_response.status_code, 403)
        self.assertEqual(ProfileCard.objects.count(), 0)

    def test_profile_block_is_saved_in_blocked_id_box_and_can_be_removed(self):
        follower_following.objects.create(
            follower_id=self.viewer.user_id,
            following_id=self.owner.user_id,
        )
        follower_following.objects.create(
            follower_id=self.owner.user_id,
            following_id=self.viewer.user_id,
        )
        block_request = self.factory.post(
            reverse('toggle_block_user'),
            data=json.dumps({'target_user_id': self.owner.user_id}),
            content_type='application/json',
        )
        block_request.session = {'user_id': self.viewer.user_id}

        response = toggle_block_user(block_request)
        block = BlockList.objects.get(blocker=self.viewer, blocked=self.owner)
        list_request = self.factory.get(reverse('blocked_users'))
        list_request.session = {'user_id': self.viewer.user_id}
        list_response = block_user_view(list_request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)['action'], 'blocked')
        self.assertFalse(follower_following.objects.filter(
            follower_id=self.viewer.user_id,
            following_id=self.owner.user_id,
        ).exists())
        self.assertFalse(follower_following.objects.filter(
            follower_id=self.owner.user_id,
            following_id=self.viewer.user_id,
        ).exists())
        self.assertEqual(list_response.status_code, 200)
        self.assertContains(list_response, f'@{self.owner.user_id}')
        self.assertContains(list_response, self.owner.first_name)

        unblock_request = self.factory.post(
            reverse('unblock_user_api'),
            {'block_id': str(block.id)},
        )
        unblock_request.session = {'user_id': self.viewer.user_id}
        unblock_response = unblock_user_api(unblock_request)

        self.assertEqual(unblock_response.status_code, 200, unblock_response.content)
        self.assertFalse(BlockList.objects.filter(pk=block.pk).exists())
        self.assertFalse(
            self.viewer.blocked_users.filter(pk=self.owner.pk).exists(),
        )

    def test_chat_and_blocked_id_page_block_actions_remove_both_follow_directions(self):
        follower_following.objects.create(
            follower_id=self.viewer.user_id,
            following_id=self.owner.user_id,
        )
        follower_following.objects.create(
            follower_id=self.owner.user_id,
            following_id=self.viewer.user_id,
        )
        chat_block_request = self.factory.post(
            reverse('toggle_block'),
            data=json.dumps({'receiver_id': self.owner.user_id}),
            content_type='application/json',
        )
        chat_block_request.session = {'user_id': self.viewer.user_id}

        chat_block_response = toggle_block(chat_block_request)

        self.assertEqual(chat_block_response.status_code, 200)
        self.assertEqual(json.loads(chat_block_response.content)['status'], 'blocked')
        self.assertFalse(follower_following.objects.filter(
            Q(follower_id=self.viewer.user_id, following_id=self.owner.user_id)
            | Q(follower_id=self.owner.user_id, following_id=self.viewer.user_id)
        ).exists())

        follower_following.objects.create(
            follower_id=self.viewer.user_id,
            following_id=self.owner.user_id,
        )
        follower_following.objects.create(
            follower_id=self.owner.user_id,
            following_id=self.viewer.user_id,
        )
        block_page_request = self.factory.post(
            reverse('blocked_users'),
            {'target_user_id': self.owner.user_id},
        )
        block_page_request.session = {'user_id': self.viewer.user_id}

        block_page_response = block_user_view(block_page_request)

        self.assertEqual(block_page_response.status_code, 200)
        self.assertFalse(follower_following.objects.filter(
            Q(follower_id=self.viewer.user_id, following_id=self.owner.user_id)
            | Q(follower_id=self.owner.user_id, following_id=self.viewer.user_id)
        ).exists())

    def test_market_order_is_created_for_selected_product(self):
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                product = Product.objects.create(
                    seller=self.owner,
                    name='Moon lamp',
                    description='A test product',
                    price='25.00',
                    image=SimpleUploadedFile('lamp.jpg', b'product image'),
                )
                request = self.factory.post(
                    reverse('place_order'),
                    data=json.dumps({
                        'product_id': str(product.id),
                        'receiver_name': 'Package Receiver',
                        'receiver_phone': '+91 9876543210',
                        'delivery_address': '10 Moon Road, Phase 2',
                        'city': 'Lunaria',
                        'state': 'Moon State',
                        'postal_code': '123456',
                        'alternate_receiver_name': 'Authorized Collector',
                        'alternate_receiver_phone': '9876543211',
                        'alternate_receiver_relationship': 'Family',
                        'delivery_instructions': 'Call on arrival.',
                    }),
                    content_type='application/json',
                )
                request.session = {'user_id': self.viewer.user_id}

                response = place_order(request)

        self.assertEqual(response.status_code, 200)
        order = MarketOrder.objects.get(buyer=self.viewer, product=product)
        self.assertEqual(
            json.loads(response.content)['order_id'],
            str(order.id),
        )
        self.assertEqual(order.receiver_name, 'Package Receiver')
        self.assertEqual(order.delivery_address, '10 Moon Road, Phase 2')
        self.assertEqual(order.alternate_receiver_name, 'Authorized Collector')
        self.assertTrue(MarketOrderUpdate.objects.filter(
            order=order,
            update_type='tracking',
            status='Pending',
        ).exists())

    def test_market_order_requires_valid_delivery_and_alternate_receiver_details(self):
        product = Product.objects.create(
            seller=self.owner,
            name='Moon lamp',
            description='A test product',
            price='25.00',
        )
        request = self.factory.post(
            reverse('place_order'),
            data=json.dumps({
                'product_id': str(product.id),
                'receiver_name': 'Receiver',
                'receiver_phone': '9876543210',
                'delivery_address': '10 Moon Road',
                'city': 'Lunaria',
                'state': 'Moon State',
                'postal_code': '123456',
                'alternate_receiver_name': 'Authorized Collector',
            }),
            content_type='application/json',
        )
        request.session = {'user_id': self.viewer.user_id}

        response = place_order(request)

        self.assertEqual(response.status_code, 400)
        self.assertIn('alternate receiver phone', json.loads(response.content)['message'])
        self.assertFalse(MarketOrder.objects.exists())

    def test_market_page_renders_delivery_checkout_without_bottom_footer(self):
        Product.objects.create(
            seller=self.owner,
            name='Moon lamp',
            description='A test product',
            price='25.00',
        )
        request = self.factory.get(reverse('my_market'))
        request.session = {'user_id': self.viewer.user_id}

        response = my_market_view(request)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Safe delivery details')
        self.assertContains(response, 'authorized person who can collect')
        self.assertContains(response, 'PLACE SECURE ORDER')
        self.assertNotContains(response, 'market-footer')
        self.assertNotContains(response, 'openCheckoutFromFooter')

    def test_reel_recorder_uses_front_camera_and_shows_post_after_recording(self):
        response = make_reel_view(self.factory.get(reverse('make_reel')))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Start Recording')
        self.assertNotContains(response, 'switchCamera')
        self.assertNotContains(response, 'Use rear camera')
        self.assertContains(response, 'capture="user"')
        self.assertContains(response, '.btn-send { display:none;')
        self.assertContains(response, 'id="previewBtn"')
        self.assertContains(response, 'onclick="toggleVideoPreview()"')
        self.assertContains(response, "previewBtn.style.display = 'inline-block';")
        self.assertContains(response, 'await preview.play()')
        self.assertContains(response, 'height:min(58dvh,620px)')
        self.assertContains(response, '.camera-stage.is-preview-playing')
        self.assertNotContains(response, 'body.video-ready')
        self.assertContains(response, "recordBtn.style.display = 'none';")
        self.assertNotContains(response, "cameraStage.style.display = 'none';")
        self.assertContains(response, "Video ready · review it or post your reel")
        self.assertContains(response, 'initCamera();')
        self.assertContains(response, "window.location.replace('/watch_show/');")
        self.assertContains(response, 'Opening your phone camera recorder')
        self.assertNotContains(response, 'MoonNativeReel')
        self.assertContains(response, 'fetchNativeRecordedVideo(file)')

    def test_native_recorded_video_is_saved_as_reel_video(self):
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                request = self.factory.post(
                    reverse('post_reel'),
                    {
                        'video': SimpleUploadedFile(
                            'reel.mp4',
                            b'test-video-bytes',
                            content_type='video/mp4',
                        ),
                    },
                )
                request.session = {'user_id': self.viewer.user_id}

                response = post_reel_view(request)

        self.assertEqual(response.status_code, 200)
        reel = UserPost.objects.get(author=self.viewer)
        self.assertEqual(reel.media_type, 'video')
        self.assertTrue(reel.is_reel)
        self.assertEqual(json.loads(response.content)['watch_url'], '/watch_show/')

    def test_reel_upload_rejects_missing_or_non_video_media(self):
        missing_request = self.factory.post(reverse('post_reel'))
        missing_request.session = {'user_id': self.viewer.user_id}
        missing_response = post_reel_view(missing_request)

        image_request = self.factory.post(
            reverse('post_reel'),
            {
                'video': SimpleUploadedFile(
                    'photo.jpg',
                    b'test-image-bytes',
                    content_type='image/jpeg',
                ),
            },
        )
        image_request.session = {'user_id': self.viewer.user_id}
        image_response = post_reel_view(image_request)

        self.assertEqual(missing_response.status_code, 400)
        self.assertEqual(image_response.status_code, 400)
        self.assertFalse(UserPost.objects.filter(author=self.viewer).exists())

    def test_seller_must_provide_valid_contact_number_before_launching_product(self):
        get_request = self.factory.get(reverse('go_to_market'))
        get_request.session = {'user_id': self.owner.user_id}
        page = market_view(get_request)
        self.assertContains(page, 'name="seller_contact_phone"')
        self.assertContains(page, 'required')

        missing_phone_request = self.factory.post(
            reverse('go_to_market'),
            {
                'name': 'Moon lamp',
                'price': '25.00',
                'description': 'A test product',
            },
        )
        missing_phone_request.session = {'user_id': self.owner.user_id}
        missing_phone_request._messages = FallbackStorage(missing_phone_request)
        missing_phone_response = market_view(missing_phone_request)

        self.assertEqual(missing_phone_response.status_code, 302)
        self.assertFalse(Product.objects.exists())

        invalid_phone_request = self.factory.post(
            reverse('go_to_market'),
            {
                'name': 'Moon lamp',
                'price': '25.00',
                'description': 'A test product',
                'seller_contact_phone': 'call me',
            },
        )
        invalid_phone_request.session = {'user_id': self.owner.user_id}
        invalid_phone_request._messages = FallbackStorage(invalid_phone_request)
        invalid_phone_response = market_view(invalid_phone_request)

        self.assertEqual(invalid_phone_response.status_code, 302)
        self.assertFalse(Product.objects.exists())

        valid_request = self.factory.post(
            reverse('go_to_market'),
            {
                'name': 'Moon lamp',
                'price': '25.00',
                'description': 'A test product',
                'seller_contact_phone': '+91 9876543210',
                'image': SimpleUploadedFile('lamp.jpg', b'product image'),
            },
        )
        valid_request.session = {'user_id': self.owner.user_id}

        valid_response = market_view(valid_request)

        self.assertEqual(valid_response.status_code, 302)
        product = Product.objects.get(name='Moon lamp')
        self.assertEqual(product.seller_contact_phone, '+91 9876543210')

    def test_alternate_market_product_launch_endpoint_also_requires_contact_number(self):
        request = self.factory.post(
            reverse('my_market'),
            {
                'name': 'Moon lamp',
                'price': '25.00',
                'description': 'A test product',
            },
        )
        request.session = {'user_id': self.owner.user_id}
        request._messages = FallbackStorage(request)

        response = my_market_view(request)

        self.assertEqual(response.status_code, 302)
        self.assertFalse(Product.objects.exists())

    def test_market_browse_product_details_offer_seller_call_link(self):
        Product.objects.create(
            seller=self.owner,
            name='Moon lamp',
            description='A test product',
            price='25.00',
            seller_contact_phone='+91 9876543210',
        )
        request = self.factory.get(reverse('my_market'))
        request.session = {'user_id': self.viewer.user_id}

        response = my_market_view(request)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Call seller:')
        self.assertContains(response, '+91 9876543210')

    def test_seller_order_history_includes_delivery_details_for_their_sales(self):
        product = Product.objects.create(
            seller=self.owner,
            name='Moon lamp',
            description='A test product',
            price='25.00',
        )
        order = MarketOrder.objects.create(
            buyer=self.viewer,
            product=product,
            receiver_name='Package Receiver',
            receiver_phone='9876543210',
            delivery_address='10 Moon Road',
            city='Lunaria',
            state='Moon State',
            postal_code='123456',
        )
        request = self.factory.get(reverse('order_history'))
        request.session = {'user_id': self.owner.user_id}

        response = my_orders_view(request)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'Ordered by @{self.viewer.user_id}')
        self.assertContains(response, order.receiver_name)
        self.assertContains(response, order.delivery_address)

    def test_seller_market_product_expands_to_full_order_details_and_tracking_form(self):
        product = Product.objects.create(
            seller=self.owner,
            name='Moon lamp',
            description='A test product',
            price='25.00',
        )
        order = MarketOrder.objects.create(
            buyer=self.viewer,
            product=product,
            receiver_name='Package Receiver',
            receiver_phone='9876543210',
            delivery_address='10 Moon Road',
            city='Lunaria',
            state='Moon State',
            postal_code='123456',
            alternate_receiver_name='Authorized Collector',
            alternate_receiver_phone='9876543211',
            delivery_instructions='Call on arrival.',
        )
        request = self.factory.get(reverse('go_to_market'))
        request.session = {'user_id': self.owner.user_id}

        response = market_view(request)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'(@{self.viewer.user_id})')
        self.assertContains(response, order.receiver_name)
        self.assertContains(response, order.delivery_address)
        self.assertContains(response, order.alternate_receiver_name)
        self.assertContains(response, 'Save tracking update')

    def test_seller_tracking_update_is_saved_and_buyer_sees_eta_and_location(self):
        product = Product.objects.create(
            seller=self.owner,
            name='Moon lamp',
            description='A test product',
            price='25.00',
        )
        order = MarketOrder.objects.create(buyer=self.viewer, product=product)
        expected_delivery = (timezone.localdate() + timedelta(days=2)).isoformat()
        request = self.factory.post(
            reverse('market_order_action', args=[str(order.pk)]),
            {
                'action': 'tracking',
                'status': 'Shipped',
                'location': 'Jaipur sorting center',
                'expected_delivery': expected_delivery,
                'message': 'Handed to courier',
                'source': 'my_market',
            },
        )
        request.session = {'user_id': self.owner.user_id}
        request._messages = FallbackStorage(request)

        response = market_order_action(request, str(order.pk))

        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        update = MarketOrderUpdate.objects.get(order=order, update_type='tracking')
        self.assertEqual(order.status, 'Shipped')
        self.assertEqual(update.location, 'Jaipur sorting center')
        self.assertEqual(update.expected_delivery.isoformat(), expected_delivery)
        self.assertEqual(update.message, 'Handed to courier')

    def test_buyer_cannot_change_seller_tracking_status(self):
        product = Product.objects.create(
            seller=self.owner,
            name='Moon lamp',
            description='A test product',
            price='25.00',
        )
        order = MarketOrder.objects.create(buyer=self.viewer, product=product)
        request = self.factory.post(
            reverse('market_order_action', args=[str(order.pk)]),
            {
                'action': 'tracking',
                'status': 'Delivered',
            },
        )
        request.session = {'user_id': self.viewer.user_id}

        with self.assertRaises(Http404):
            market_order_action(request, str(order.pk))

        order.refresh_from_db()
        self.assertEqual(order.status, 'Pending')
        self.assertFalse(MarketOrderUpdate.objects.filter(
            order=order,
            update_type='tracking',
        ).exists())

    def test_buyer_complaint_and_experience_feedback_are_saved(self):
        product = Product.objects.create(
            seller=self.owner,
            name='Moon lamp',
            description='A test product',
            price='25.00',
        )
        order = MarketOrder.objects.create(buyer=self.viewer, product=product)
        complaint_request = self.factory.post(
            reverse('market_order_action', args=[str(order.pk)]),
            {
                'action': 'complaint',
                'category': 'Order not received',
                'message': 'The delivery date passed.',
            },
        )
        complaint_request.session = {'user_id': self.viewer.user_id}
        complaint_request._messages = FallbackStorage(complaint_request)

        complaint_response = market_order_action(complaint_request, str(order.pk))

        feedback_request = self.factory.post(
            reverse('market_order_action', args=[str(order.pk)]),
            {
                'action': 'feedback',
                'rating': '5',
                'message': 'Great experience.',
            },
        )
        feedback_request.session = {'user_id': self.viewer.user_id}
        feedback_request._messages = FallbackStorage(feedback_request)

        feedback_response = market_order_action(feedback_request, str(order.pk))

        self.assertEqual(complaint_response.status_code, 302)
        self.assertEqual(feedback_response.status_code, 302)
        self.assertEqual(
            MarketOrderUpdate.objects.filter(order=order, update_type='complaint').count(),
            1,
        )
        feedback = MarketOrderUpdate.objects.get(order=order, update_type='feedback')
        self.assertEqual(feedback.rating, 5)
        self.assertEqual(feedback.message, 'Great experience.')

    def test_market_order_reports_missing_product_and_requires_login(self):
        missing_product_request = self.factory.post(
            reverse('place_order'),
            data=json.dumps({'product_id': 'not-an-object-id'}),
            content_type='application/json',
        )
        missing_product_request.session = {'user_id': self.viewer.user_id}
        missing_product_response = place_order(missing_product_request)

        anonymous_request = self.factory.post(
            reverse('place_order'),
            data=json.dumps({'product_id': '0123456789abcdef01234567'}),
            content_type='application/json',
        )
        anonymous_request.session = {}
        anonymous_response = place_order(anonymous_request)

        self.assertEqual(missing_product_response.status_code, 404)
        self.assertEqual(anonymous_response.status_code, 401)
        self.assertFalse(MarketOrder.objects.exists())

    def test_achievement_charts_use_real_followers_post_and_story_activity(self):
        first_post = UserPost.objects.create(author=self.owner)
        second_post = UserPost.objects.create(author=self.owner)
        first_post.likes.add(self.viewer)
        second_post.likes.add(self.viewer)
        PostView.objects.create(post=first_post, viewer_id='post-viewer')
        PostView.objects.create(post=second_post, viewer_id='post-viewer')
        follower_following.objects.create(
            follower_id=self.viewer.user_id,
            following_id=self.owner.user_id,
        )
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                story = Story.objects.create(
                    author=self.owner,
                    story_media=SimpleUploadedFile('achievement-story.jpg', b'story'),
                    media_type='image',
                )
                StoryView.objects.create(story=story, viewer_id='story-viewer-1')
                StoryView.objects.create(story=story, viewer_id='story-viewer-2')

                request = self.factory.get(reverse('achievement_view'))
                request.session = {'user_id': self.owner.user_id}
                response = achievement_view(request)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '9+')
        self.assertContains(response, '>1</h3><p>FOLLOWERS</p>')
        self.assertContains(response, '[1, 1]')
        self.assertContains(response, '[2]')
        self.assertNotContains(response, '84%')

    def test_partial_privacy_save_does_not_reset_other_choices(self):
        self.owner.who_can_comment = 'no_one'
        self.owner.who_can_read = 'trackers'
        self.owner.who_can_message = 'no_one'
        self.owner.save()
        request = self.factory.post(
            reverse('privacy'),
            {'who_can_story': 'no_one'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        request.session = {'user_id': self.owner.user_id}

        response = privacy_view(request)
        self.owner.refresh_from_db()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.owner.who_can_story, 'no_one')
        self.assertEqual(self.owner.who_can_comment, 'no_one')
        self.assertEqual(self.owner.who_can_read, 'trackers')
        self.assertEqual(self.owner.who_can_message, 'no_one')

        page_request = self.factory.get(reverse('privacy'))
        page_request.session = {'user_id': self.owner.user_id}
        page_response = privacy_view(page_request)
        self.assertEqual(page_response.status_code, 200)
        self.assertContains(page_response, 'Who can reply to your story?')
        self.assertContains(page_response, 'Who can message you?')

    def test_story_media_endpoint_respects_nobody_and_followers_only(self):
        story = Story.objects.create(
            author=self.owner,
            story_media=SimpleUploadedFile('story.jpg', b'private-media', content_type='image/jpeg'),
            media_type='image',
            mentions=[self.viewer.user_id],
        )
        self.owner.who_can_story = 'no_one'
        self.owner.save()
        request = self.factory.get(reverse('protected_story_media', args=[story.id]))
        request.session = {'user_id': self.viewer.user_id}

        hidden_response = protected_story_media(request, str(story.id))
        self.assertEqual(hidden_response.status_code, 404)

        self.owner.who_can_story = 'trackers'
        self.owner.save()
        follower_following.objects.create(
            follower_id=self.viewer.user_id,
            following_id=self.owner.user_id,
        )
        self.owner.blocked_users.add(self.viewer)
        blocked_response = protected_story_media(request, str(story.id))
        self.assertEqual(blocked_response.status_code, 404)
        self.owner.blocked_users.remove(self.viewer)

        visible_response = protected_story_media(request, str(story.id))
        self.assertEqual(visible_response.status_code, 200)
        visible_response.close()

    def test_story_page_only_includes_stories_for_allowed_followers(self):
        story = Story.objects.create(
            author=self.owner,
            story_media=SimpleUploadedFile('story.jpg', b'private-media', content_type='image/jpeg'),
            media_type='image',
            music_url='https://example.com/song-preview.mp3',
            music_start_seconds=7.5,
            music_duration_seconds=20,
        )
        self.owner.who_can_story = 'no_one'
        self.owner.save()
        request = self.factory.get(reverse('view_stories', args=[self.owner.user_id]))
        request.session = {'user_id': self.viewer.user_id}

        hidden_response = view_stories(request, self.owner.user_id)
        self.assertEqual(hidden_response.status_code, 302)

        self.owner.who_can_story = 'trackers'
        self.owner.save()
        follower_following.objects.create(
            follower_id=self.viewer.user_id,
            following_id=self.owner.user_id,
        )
        visible_response = view_stories(request, self.owner.user_id)
        self.assertEqual(visible_response.status_code, 200)
        self.assertContains(visible_response, f'/story_media/{story.id}/')
        self.assertContains(
            visible_response,
            'data-music-start="7.5" data-music-duration="20"',
        )
        self.assertContains(visible_response, 'Add to yours')

        selected_request = self.factory.get(
            reverse('view_stories', args=[self.owner.user_id]),
            {'start_id': str(story.id)},
        )
        selected_request.session = {'user_id': self.viewer.user_id}
        selected_response = view_stories(selected_request, self.owner.user_id)
        self.assertContains(
            selected_response,
            f"const requestedStoryId = '{story.id}';",
        )

    def test_always_memories_saves_story_once_and_folder_id_route_accepts_object_id(self):
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                story = Story.objects.create(
                    author=self.owner,
                    story_media=SimpleUploadedFile(
                        'memory.jpg',
                        b'story-media',
                        content_type='image/jpeg',
                    ),
                    media_type='image',
                    allow_gallery_save=True,
                    music_start_seconds=6.5,
                    music_duration_seconds=20,
                    music_embedded=True,
                )
                request = self.factory.post(
                    reverse('save_to_memories'),
                    {'story_id': str(story.id), 'memory_name': 'Memories'},
                )
                request.session = {'user_id': self.owner.user_id}

                first_save = save_to_memories(request)
                second_save = save_to_memories(request)
                folder = MemoryFolder.objects.get(user=self.owner, memory_name='Memories')
                get_request = self.factory.get(
                    reverse('get_memory_stories', args=[str(folder.id)]),
                )
                get_request.session = {'user_id': self.owner.user_id}
                memory_response = get_memory_stories(
                    get_request,
                    str(folder.id),
                )

                self.assertEqual(first_save.status_code, 200)
                self.assertEqual(json.loads(first_save.content)['status'], 'success')
                self.assertEqual(second_save.status_code, 200)
                self.assertTrue(json.loads(second_save.content)['already_saved'])
                self.assertEqual(StoryMemory.objects.filter(folder=folder).count(), 1)
                self.assertEqual(memory_response.status_code, 200, memory_response.content)
                self.assertEqual(
                    json.loads(memory_response.content)['stories'][0]['media_type'],
                    'image',
                )
                self.assertEqual(
                    json.loads(memory_response.content)['stories'][0]['music_start_seconds'],
                    6.5,
                )
                self.assertEqual(
                    json.loads(memory_response.content)['stories'][0]['music_duration_seconds'],
                    20,
                )
                self.assertTrue(
                    json.loads(memory_response.content)['stories'][0]['music_embedded'],
                )

    def test_always_memories_only_allows_story_owner_to_save(self):
        story = Story.objects.create(
            author=self.owner,
            story_media=SimpleUploadedFile(
                'memory.jpg',
                b'story-media',
                content_type='image/jpeg',
            ),
            media_type='image',
        )
        request = self.factory.post(
            reverse('save_to_memories'),
            {'story_id': str(story.id), 'memory_name': 'Memories'},
        )
        request.session = {'user_id': self.viewer.user_id}

        response = save_to_memories(request)

        self.assertEqual(response.status_code, 403)

    def test_gallery_export_returns_media_metadata_without_saving_to_memories(self):
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                story = Story.objects.create(
                    author=self.owner,
                    story_media=SimpleUploadedFile('story.mp4', b'story-media'),
                    media_type='video',
                    music_title='Story song',
                    music_artist='Story artist',
                    music_url='https://example.com/story-preview.mp3',
                    music_embedded=True,
                    allow_gallery_save=True,
                )
                story_request = self.factory.post(
                    reverse('save_story_to_gallery'),
                    {'story_id': str(story.id)},
                )
                story_request.session = {'user_id': self.viewer.user_id}
                story_response = save_story_to_gallery(story_request)

                post = UserPost.objects.create(
                    author=self.owner,
                    post_image=SimpleUploadedFile('post.jpg', b'post-media'),
                    media_type='image',
                    post_music='Post soundtrack',
                    allow_gallery_save=True,
                )
                post_request = self.factory.post(
                    reverse('save_post_to_gallery'),
                    {'post_id': str(post.id)},
                )
                post_request.session = {'user_id': self.viewer.user_id}
                post_response = save_post_to_gallery(post_request)

                self.assertEqual(story_response.status_code, 200)
                self.assertEqual(post_response.status_code, 200)
                self.assertEqual(
                    json.loads(story_response.content)['music_url'],
                    'https://example.com/story-preview.mp3',
                )
                self.assertTrue(
                    json.loads(story_response.content)['music_embedded'],
                )
                self.assertEqual(
                    json.loads(post_response.content)['media_type'],
                    'image',
                )
                self.assertFalse(
                    MemoryFolder.objects.filter(
                        user=self.viewer,
                        memory_name='Memories',
                    ).exists()
                )

    def test_gallery_export_is_available_without_a_creator_prompt(self):
        story = Story.objects.create(
            author=self.owner,
            story_media=SimpleUploadedFile('story.jpg', b'story-media'),
            media_type='image',
        )
        post = UserPost.objects.create(
            author=self.owner,
            post_image=SimpleUploadedFile('post.jpg', b'post-media'),
            media_type='image',
        )

        story_request = self.factory.post(
            reverse('save_story_to_gallery'),
            {'story_id': str(story.id)},
        )
        story_request.session = {'user_id': self.viewer.user_id}
        post_request = self.factory.post(
            reverse('save_post_to_gallery'),
            {'post_id': str(post.id)},
        )
        post_request.session = {'user_id': self.viewer.user_id}

        self.assertEqual(save_story_to_gallery(story_request).status_code, 200)
        self.assertEqual(save_post_to_gallery(post_request).status_code, 200)

    def test_profile_movement_grid_opens_the_selected_memory_item(self):
        folder = MemoryFolder.objects.create(user=self.owner, memory_name='Memories')
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                memory = StoryMemory.objects.create(
                    folder=folder,
                    story_media=SimpleUploadedFile('movement.jpg', b'movement'),
                    media_type='image',
                )
                request = self.factory.get(reverse('tm_profile', args=[self.owner.user_id]))
                request.session = {'user_id': self.owner.user_id}

                response = profile_view(request, self.owner.user_id)

                self.assertEqual(response.status_code, 200)
                self.assertContains(
                    response,
                    f"openMemoryPanel('{folder.id}', '{memory.id}')",
                )
                self.assertContains(response, f"deleteMemory(event, '{memory.id}')")

    def test_delete_memory_only_allows_owner_and_removes_media(self):
        folder = MemoryFolder.objects.create(user=self.owner, memory_name='Memories')
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                memory = StoryMemory.objects.create(
                    folder=folder,
                    story_media=SimpleUploadedFile('movement.jpg', b'movement'),
                    media_type='image',
                )
                media_name = memory.story_media.name
                request = self.factory.post(
                    reverse('delete_memory', args=[str(memory.id)]),
                )
                request.session = {'user_id': self.viewer.user_id}
                denied_response = delete_memory(request, str(memory.id))
                self.assertEqual(denied_response.status_code, 403)
                self.assertTrue(StoryMemory.objects.filter(id=memory.id).exists())

                request.session = {'user_id': self.owner.user_id}
                response = delete_memory(request, str(memory.id))

                self.assertEqual(response.status_code, 200)
                self.assertFalse(StoryMemory.objects.filter(id=memory.id).exists())
                self.assertFalse(memory.story_media.storage.exists(media_name))

    def test_post_reaching_100_unique_views_sends_one_milestone_notification(self):
        post = UserPost.objects.create(author=self.owner, post_caption='A milestone post')
        for index in range(98):
            PostView.objects.create(post=post, viewer_id=f'viewer-{index}')
        request = self.factory.get(
            reverse('show_user_posts', args=[self.owner.user_id]),
            {'post_id': str(post.id)},
        )
        request.session = {'user_id': self.viewer.user_id}

        first_response = show_user_posts(request, self.owner.user_id)
        repeat_response = show_user_posts(request, self.owner.user_id)

        self.assertEqual(first_response.status_code, 200)
        self.assertEqual(repeat_response.status_code, 200)
        self.assertEqual(PostView.objects.filter(post=post).count(), 99)
        # A second distinct account reaches the 100-view threshold.
        second_viewer = self._create_user('second-viewer')
        request.session = {'user_id': second_viewer.user_id}
        show_user_posts(request, self.owner.user_id)
        milestone = Notification.objects.filter(
            user_id=self.owner.user_id,
            notification_type='POST_MILESTONE',
            sender_id=str(post.id),
        )
        self.assertEqual(PostView.objects.filter(post=post).count(), 100)
        self.assertEqual(milestone.count(), 1)
        self.assertIn('100 views', milestone.first().message)
        follower_notice = Notification.objects.filter(
            user_id=self.viewer.user_id,
            notification_type='POST_MILESTONE',
            sender_id=str(post.id),
        )
        self.assertEqual(follower_notice.count(), 1)

    def test_public_story_reaching_100_views_notifies_all_users(self):
        story = Story.objects.create(
            author=self.owner,
            story_media=SimpleUploadedFile('milestone.jpg', b'story'),
            media_type='image',
        )
        for index in range(99):
            StoryView.objects.create(story=story, viewer_id=f'story-viewer-{index}')
        request = self.factory.post(
            reverse('record_story_view', args=[str(story.id)]),
        )
        request.session = {'user_id': self.viewer.user_id}

        response = record_story_view(request, str(story.id))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(StoryView.objects.filter(story=story).count(), 100)
        self.assertTrue(Notification.objects.filter(
            user_id=self.viewer.user_id,
            display_id=self.owner.user_id,
            notification_type='STORY_MILESTONE',
            sender_id=str(story.id),
            message__contains='100 views',
        ).exists())

    def test_post_reaching_100_likes_sends_milestone_notification(self):
        post = UserPost.objects.create(author=self.owner)
        for index in range(98):
            liker = self._create_user(f'liker-{index}')
            PostLike.objects.create(post=post, user=liker)
        post.likes.add(self.viewer)
        request = self.factory.post(
            reverse('toggle_like'),
            data=json.dumps({'post_id': str(post.id)}),
            content_type='application/json',
        )
        request.session = {'user_id': self._create_user('last-liker').user_id}

        response = toggle_like_view(request)

        self.assertEqual(response.status_code, 200)
        milestone = Notification.objects.get(
            user_id=self.owner.user_id,
            notification_type='POST_MILESTONE',
            sender_id=str(post.id),
        )
        self.assertIn('100 likes', milestone.message)

    def test_post_comment_and_share_notify_post_owner(self):
        post = UserPost.objects.create(author=self.owner)
        comment_request = self.factory.post(
            reverse('add_comment'),
            data=json.dumps({'post_id': str(post.id), 'text': 'Nice post'}),
            content_type='application/json',
        )
        comment_request.session = {'user_id': self.viewer.user_id}
        comment_response = add_comment_view(comment_request)

        share_request = self.factory.post(
            reverse('share_post'),
            data=json.dumps({
                'post_id': str(post.id),
                'receiver_id': self._create_user('share-recipient').user_id,
            }),
            content_type='application/json',
        )
        share_request.session = {'user_id': self.viewer.user_id}
        share_response = share_post_direct(share_request)

        self.assertEqual(comment_response.status_code, 200)
        self.assertEqual(share_response.status_code, 200)
        self.assertTrue(Notification.objects.filter(
            user_id=self.owner.user_id,
            display_id=self.viewer.user_id,
            notification_type='POST_COMMENT',
            sender_id=str(post.id),
        ).exists())
        share_notice = Notification.objects.get(
            user_id=self.owner.user_id,
            display_id=self.viewer.user_id,
            notification_type='POST_SHARE',
            sender_id=str(post.id),
        )
        self.assertIn('share-recipient', share_notice.message)
        shared_message = Message.objects.get(
            sender=self.viewer,
            receiver__user_id='share-recipient',
        )
        self.assertEqual(shared_message.body, f'moon-post:{post.id}')

    def test_profile_share_sends_profile_identity_not_url(self):
        request = self.factory.post(
            reverse('api_send_link'),
            data=json.dumps({
                'receiver_id': self.owner.user_id,
                'link': f'/tm_profile/{self.viewer.user_id}/',
            }),
            content_type='application/json',
        )
        request.session = {'user_id': self.owner.user_id}

        response = api_send_profile_link(request)
        shared_message = Message.objects.get(
            sender=self.owner,
            receiver=self.owner,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(shared_message.body, f'moon-profile:{self.viewer.user_id}')

    def test_personal_chat_renders_share_cards_local_time_and_seen_status(self):
        post = UserPost.objects.create(author=self.viewer, post_caption='A shared caption')
        sent_post = Message.objects.create(
            sender=self.viewer,
            receiver=self.owner,
            body=f'moon-post:{post.id}',
        )
        sent_profile = Message.objects.create(
            sender=self.viewer,
            receiver=self.owner,
            body=f'moon-profile:{self.owner.user_id}',
        )
        incoming = Message.objects.create(
            sender=self.owner,
            receiver=self.viewer,
            body='Hello',
            is_read=False,
            is_seen=False,
        )

        request = self.factory.get(reverse('personal_chat', args=[self.owner.user_id]))
        request.session = {'user_id': self.viewer.user_id}
        response = personal_chat(request, self.owner.user_id)

        incoming.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'/show_user_posts/{self.viewer.user_id}/?post_id={post.id}')
        self.assertContains(response, 'A shared caption')
        self.assertContains(response, f'/tm_profile/{self.owner.user_id}/')
        self.assertContains(response, 'data-timestamp=')
        self.assertContains(response, 'Intl.DateTimeFormat')
        self.assertContains(response, 'message-seen-dot unseen')
        self.assertContains(response, 'chatBox.scrollTop = chatBox.scrollHeight')
        self.assertContains(response, 'flex:1 1 0; min-height:0; overflow-y:auto')
        self.assertContains(response, "if (savedTarget) savedTarget.scrollIntoView({ block: 'center' });")
        self.assertContains(response, 'else chatBox.scrollTop = chatBox.scrollHeight;')
        self.assertNotContains(response, 'chatScrollStateKey')
        self.assertTrue(incoming.is_read)
        self.assertTrue(incoming.is_seen)
        self.assertEqual(sent_post.receiver, self.owner)
        self.assertEqual(sent_profile.receiver, self.owner)

    def test_chat_seen_status_only_exposes_this_senders_messages(self):
        sent = Message.objects.create(
            sender=self.viewer,
            receiver=self.owner,
            body='Sent',
            is_seen=True,
        )
        other = self._create_user('other')
        Message.objects.create(sender=self.viewer, receiver=other, body='Other chat', is_seen=True)
        request = self.factory.get(
            reverse('personal_chat_seen_status', args=[self.owner.user_id]),
        )
        request.session = {'user_id': self.viewer.user_id}

        response = personal_chat_seen_status(request, self.owner.user_id)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            json.loads(response.content)['seen_message_ids'],
            [str(sent.id)],
        )

    def test_profile_share_notifies_profile_owner(self):
        recipient = self._create_user('profile-recipient')
        request = self.factory.post(
            reverse('api_send_link'),
            data=json.dumps({
                'receiver_id': recipient.user_id,
                'link': f'/tm_profile/{self.owner.user_id}/',
            }),
            content_type='application/json',
        )
        request.session = {'user_id': self.viewer.user_id}

        response = api_send_profile_link(request)

        self.assertEqual(response.status_code, 200)
        notice = Notification.objects.get(
            user_id=self.owner.user_id,
            display_id=self.viewer.user_id,
            notification_type='PROFILE_SHARE',
        )
        self.assertIn(recipient.user_id, notice.message)

    def test_notify_page_renders_new_alert_types_and_marks_them_read(self):
        milestone = Notification.objects.create(
            user_id=self.owner.user_id,
            display_id=self.owner.user_id,
            sender_id='0123456789abcdef01234567',
            notification_type='POST_MILESTONE',
            message='Your post reached 100 views.',
        )
        share_alert = Notification.objects.create(
            user_id=self.owner.user_id,
            display_id=self.viewer.user_id,
            sender_id='0123456789abcdef01234567',
            notification_type='POST_SHARE',
            message='shared your post with @recipient.',
        )
        Notification.objects.create(
            user_id=self.owner.user_id,
            display_id=self.viewer.user_id,
            sender_id='0123456789abcdef01234567',
            notification_type='POST_LIKE',
            message='liked your post.',
        )
        Notification.objects.create(
            user_id=self.owner.user_id,
            display_id=self.viewer.user_id,
            sender_id='0123456789abcdef01234567',
            notification_type='POST_COMMENT',
            message='commented on your post: "Nice post"',
        )
        Notification.objects.create(
            user_id=self.owner.user_id,
            display_id=self.viewer.user_id,
            sender_id='0123456789abcdef01234567',
            notification_type='STORY_MENTION',
            message='@viewer mentioned you in a story.',
        )
        request = self.factory.get(reverse('tm_notify'))
        request.session = {'user_id': self.owner.user_id}

        response = notify_view(request)
        milestone.refresh_from_db()
        share_alert.refresh_from_db()

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Your post reached 100 views.')
        self.assertContains(response, 'shared your post with @recipient.')
        self.assertContains(response, 'liked your post.')
        self.assertContains(response, 'commented on your post')
        self.assertContains(response, 'mentioned you in a story.')
        self.assertContains(
            response,
            "/view_stories/viewer/?start_id=0123456789abcdef01234567",
        )
        self.assertContains(response, '5 New')
        self.assertTrue(milestone.is_read)
        self.assertTrue(share_alert.is_read)

    def test_two_factor_sends_owner_approval_and_waits_until_approved(self):
        self.owner.security_question = 'Favorite color?'
        self.owner.security_answer = 'blue'
        self.owner.two_factor_auth = True
        self.owner.save()
        request = self.factory.post(
            reverse('two_factor_verify'),
            {'answer': 'BLUE'},
            HTTP_USER_AGENT='Test login device',
        )
        request.session = {'temp_login_user': self.owner.user_id}

        verify_response = two_factor_verify_view(request)
        approval_request = LoginApprovalRequest.objects.get(user=self.owner)
        notice = Notification.objects.get(
            user_id=self.owner.user_id,
            notification_type='LOGIN_APPROVAL',
            sender_id=str(approval_request.id),
        )
        self.assertEqual(verify_response.status_code, 200)
        self.assertEqual(json.loads(verify_response.content)['status'], 'waiting_approval')
        self.assertIn('Test login device', notice.message)

        waiting_request = self.factory.get(reverse('device_waiting'))
        waiting_request.session = {
            'temp_login_user': self.owner.user_id,
            'pending_approval_user': self.owner.user_id,
            'login_approval_request_id': str(approval_request.id),
        }
        waiting_response = device_waiting_view(waiting_request)
        self.assertEqual(waiting_response.status_code, 200)
        self.assertContains(waiting_response, 'Check the Moon Alerts')

        owner_request = self.factory.post(
            reverse('login_approval', args=[str(approval_request.id)]),
            {'action': 'approve'},
        )
        owner_request.session = {'user_id': self.owner.user_id}
        approval_page_request = self.factory.get(
            reverse('login_approval', args=[str(approval_request.id)]),
        )
        approval_page_request.session = {'user_id': self.owner.user_id}
        approval_page_response = login_approval_view(
            approval_page_request,
            str(approval_request.id),
        )
        self.assertContains(approval_page_response, 'Close approval request')
        self.assertContains(approval_page_response, reverse('tm_notify'))

        approve_response = login_approval_view(owner_request, str(approval_request.id))
        self.assertEqual(approve_response.status_code, 200)
        self.assertEqual(json.loads(approve_response.content)['status'], 'approved')

        poll_request = self.factory.get(reverse('login_approval_status'))
        poll_request.session = {
            'temp_login_user': self.owner.user_id,
            'pending_approval_user': self.owner.user_id,
            'login_approval_request_id': str(approval_request.id),
        }
        poll_response = login_approval_status(poll_request)
        self.assertEqual(json.loads(poll_response.content)['status'], 'approved')
        self.assertEqual(poll_request.session['user_id'], self.owner.user_id)

    def test_other_account_cannot_approve_login_request(self):
        approval_request = LoginApprovalRequest.objects.create(
            user=self.owner,
            expires_at=timezone.now() + timedelta(minutes=10),
        )
        request = self.factory.post(
            reverse('login_approval', args=[str(approval_request.id)]),
            {'action': 'approve'},
        )
        request.session = {'user_id': self.viewer.user_id}

        response = login_approval_view(request, str(approval_request.id))

        self.assertEqual(response.status_code, 403)
        approval_request.refresh_from_db()
        self.assertEqual(approval_request.status, 'pending')

    def test_story_comment_notifies_story_owner(self):
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                story = Story.objects.create(
                    author=self.owner,
                    story_media=SimpleUploadedFile('commented-story.jpg', b'story'),
                    media_type='image',
                )
                request = self.factory.post(
                    reverse('add_story_comment', args=[str(story.id)]),
                    data=json.dumps({'comment': 'Lovely story'}),
                    content_type='application/json',
                )
                request.session = {'user_id': self.viewer.user_id}

                response = add_story_comment(request, str(story.id))

                self.assertEqual(response.status_code, 200)
                self.assertTrue(Notification.objects.filter(
                    user_id=self.owner.user_id,
                    display_id=self.viewer.user_id,
                    notification_type='STORY_COMMENT',
                    sender_id=str(story.id),
                ).exists())

    def test_story_owner_can_see_unique_viewers_and_open_counts(self):
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                story = Story.objects.create(
                    author=self.owner,
                    story_media=SimpleUploadedFile('view-count-story.jpg', b'story'),
                    media_type='image',
                )
                request = self.factory.post(
                    reverse('record_story_view', args=[str(story.id)]),
                )
                request.session = {'user_id': self.viewer.user_id}

                first_view = record_story_view(request, str(story.id))
                second_view = record_story_view(request, str(story.id))

                owner_request = self.factory.get(
                    reverse('get_story_viewers', args=[str(story.id)]),
                )
                owner_request.session = {'user_id': self.owner.user_id}
                viewers_response = get_story_viewers(owner_request, str(story.id))

                non_owner_request = self.factory.get(
                    reverse('get_story_viewers', args=[str(story.id)]),
                )
                non_owner_request.session = {'user_id': self.viewer.user_id}
                forbidden_response = get_story_viewers(
                    non_owner_request,
                    str(story.id),
                )

        self.assertEqual(first_view.status_code, 200)
        self.assertEqual(second_view.status_code, 200, second_view.content)
        self.assertEqual(forbidden_response.status_code, 403)
        result = json.loads(viewers_response.content)
        self.assertEqual(result['count'], 1)
        self.assertEqual(result['total_views'], 2)
        self.assertEqual(result['viewers'][0]['user_id'], self.viewer.user_id)
        self.assertEqual(result['viewers'][0]['view_count'], 2)

    def test_story_owner_open_does_not_count_as_a_view(self):
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                story = Story.objects.create(
                    author=self.owner,
                    story_media=SimpleUploadedFile('own-story.jpg', b'story'),
                    media_type='image',
                )
                request = self.factory.post(
                    reverse('record_story_view', args=[str(story.id)]),
                )
                request.session = {'user_id': self.owner.user_id}
                response = record_story_view(request, str(story.id))

        self.assertEqual(response.status_code, 200)
        self.assertFalse(StoryView.objects.filter(story=story).exists())
        self.assertEqual(story.viewers.count(), 0)

    def test_story_reply_is_delivered_as_a_chat_message(self):
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                story = Story.objects.create(
                    author=self.owner,
                    story_media=SimpleUploadedFile('reply-story.jpg', b'story'),
                    media_type='image',
                )
                request = self.factory.post(
                    reverse('send_story_message'),
                    data=json.dumps({
                        'story_id': str(story.id),
                        'message': 'Lovely story',
                    }),
                    content_type='application/json',
                )
                request.session = {'user_id': self.viewer.user_id}

                response = send_story_message(request)

        self.assertEqual(response.status_code, 200)
        chat_message = Message.objects.get(
            sender=self.viewer,
            receiver=self.owner,
        )
        self.assertEqual(
            chat_message.body,
            f'moon-story:{story.id}\nReplied to your story: Lovely story',
        )

        chat_request = self.factory.get(
            reverse('personal_chat', args=[self.viewer.user_id]),
        )
        chat_request.session = {'user_id': self.owner.user_id}
        chat_response = personal_chat(chat_request, self.viewer.user_id)

        self.assertEqual(chat_response.status_code, 200)
        self.assertContains(
            chat_response,
            f'/view_stories/{self.owner.user_id}/?start_id={story.id}',
        )
        self.assertContains(chat_response, f'/story_media/{story.id}/')
        self.assertContains(chat_response, 'Replied to your story: Lovely story')

    def test_story_reply_respects_reply_privacy_and_chat_blocks(self):
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                story = Story.objects.create(
                    author=self.owner,
                    story_media=SimpleUploadedFile('restricted-story.jpg', b'story'),
                    media_type='image',
                )
                request = self.factory.post(
                    reverse('send_story_message'),
                    data=json.dumps({
                        'story_id': str(story.id),
                        'message': 'A reply',
                    }),
                    content_type='application/json',
                )
                request.session = {'user_id': self.viewer.user_id}

                self.owner.who_can_story_comment = 'no_one'
                self.owner.save()
                privacy_response = send_story_message(request)

                self.owner.who_can_story_comment = 'all_over'
                self.owner.who_can_message = 'no_one'
                self.owner.save()
                message_privacy_response = send_story_message(request)

                self.owner.who_can_message = 'all_over'
                self.owner.save()
                BlockList.objects.create(blocker=self.owner, blocked=self.viewer)
                blocked_response = send_story_message(request)

        self.assertEqual(privacy_response.status_code, 403)
        self.assertEqual(message_privacy_response.status_code, 403)
        self.assertEqual(blocked_response.status_code, 403)
        self.assertFalse(Message.objects.filter(sender=self.viewer, receiver=self.owner).exists())

    def test_unfollow_and_followed_story_create_notifications(self):
        follower_following.objects.create(
            follower_id=self.viewer.user_id,
            following_id=self.owner.user_id,
        )
        unfollow_request = self.factory.post(
            reverse('toggle_follow'),
            data=json.dumps({'target_user_id': self.owner.user_id}),
            content_type='application/json',
        )
        unfollow_request.session = {'user_id': self.viewer.user_id}
        unfollow_response = toggle_follow_view(unfollow_request)
        unfollow_notice = Notification.objects.filter(
            user_id=self.owner.user_id,
            display_id=self.viewer.user_id,
            notification_type='UNFOLLOW_ALERT',
        )

        follower_following.objects.create(
            follower_id=self.viewer.user_id,
            following_id=self.owner.user_id,
        )
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                story_request = self.factory.post(
                    reverse('upload_story_url'),
                    {'story_file': SimpleUploadedFile('new-story.jpg', b'story')},
                )
                story_request.session = {'user_id': self.owner.user_id}
                story_response = upload_story(story_request)

        self.assertEqual(unfollow_response.status_code, 200)
        self.assertEqual(unfollow_notice.count(), 1)
        self.assertEqual(story_response.status_code, 200)
        self.assertTrue(Notification.objects.filter(
            user_id=self.viewer.user_id,
            display_id=self.owner.user_id,
            notification_type='STORY_ALERT',
        ).exists())

    def test_post_stars_show_giver_and_their_star_count(self):
        post = UserPost.objects.create(author=self.owner, allow_stars=True)
        PostStar.objects.create(post=post, user=self.viewer, stars_given=4)
        request = self.factory.get(reverse('post_star_details', args=[post.id]))
        request.session = {'user_id': self.viewer.user_id}

        response = post_star_details(request, str(post.id))

        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual(payload['star_givers'], [
            {'user_id': self.viewer.user_id, 'stars_given': 4},
        ])

    def test_show_user_posts_renders_enabled_stars_below_post(self):
        post = UserPost.objects.create(author=self.owner, allow_stars=True)
        PostStar.objects.create(post=post, user=self.viewer, stars_given=3)
        request = self.factory.get(
            reverse('show_user_posts', args=[self.owner.user_id]),
        )
        request.session = {'user_id': self.viewer.user_id}

        response = show_user_posts(request, self.owner.user_id)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'You: 3/5')
        self.assertContains(response, f'id="star-box-{post.id}"')

    def test_feed_renders_enabled_stars_below_post(self):
        post = UserPost.objects.create(author=self.owner, allow_stars=True)
        PostStar.objects.create(post=post, user=self.viewer, stars_given=2)
        follower_following.objects.create(
            follower_id=self.viewer.user_id,
            following_id=self.owner.user_id,
        )
        request = self.factory.get(reverse('tm_feed_area'))
        request.session = {'user_id': self.viewer.user_id}

        response = tm_feed_area_view(request)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'You: 2/5')
        self.assertContains(response, f'id="star-box-{post.id}"')

    def test_feed_shows_animated_unread_notification_indicator_only_when_unread(self):
        request = self.factory.get(reverse('tm_feed_area'))
        request.session = {'user_id': self.viewer.user_id}

        no_alert_response = tm_feed_area_view(request)
        self.assertNotContains(no_alert_response, 'aria-label="0 unread notifications"')

        Notification.objects.create(
            user_id=self.viewer.user_id,
            display_id=self.owner.user_id,
            notification_type='POST_LIKE',
            message='liked your post.',
        )
        unread_response = tm_feed_area_view(request)

        self.assertContains(unread_response, 'notification-unread-dot')
        self.assertContains(unread_response, '1 unread notifications')

    def test_feed_shows_animated_chat_indicator_only_when_messages_are_unread(self):
        request = self.factory.get(reverse('tm_feed_area'))
        request.session = {'user_id': self.viewer.user_id}

        no_message_response = tm_feed_area_view(request)
        self.assertNotContains(no_message_response, 'aria-label="0 unread messages"')

        Message.objects.create(
            sender=self.owner,
            receiver=self.viewer,
            body='Unread message',
        )
        unread_response = tm_feed_area_view(request)

        self.assertContains(unread_response, 'aria-label="1 unread messages"')
        self.assertContains(unread_response, '1 unread messages')

    def test_feed_explore_more_shows_readable_posts_from_public_accounts(self):
        followed_post = UserPost.objects.create(
            author=self.owner,
            post_caption='Followed post',
        )
        follower_following.objects.create(
            follower_id=self.viewer.user_id,
            following_id=self.owner.user_id,
        )

        public_user = self._create_user('public-explore')
        public_post = UserPost.objects.create(
            author=public_user,
            post_caption='Public explore post',
        )
        private_user = self._create_user('private-explore')
        private_user.is_private = True
        private_user.save()
        UserPost.objects.create(
            author=private_user,
            post_caption='Private account post',
        )
        restricted_user = self._create_user('restricted-explore')
        restricted_user.who_can_read = 'trackers'
        restricted_user.save()
        UserPost.objects.create(
            author=restricted_user,
            post_caption='Restricted public post',
        )

        request = self.factory.get(reverse('tm_feed_area'))
        request.session = {'user_id': self.viewer.user_id}

        response = tm_feed_area_view(request)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Explore More')
        self.assertContains(response, 'Public explore post')
        self.assertNotContains(response, 'Private account post')
        self.assertNotContains(response, 'Restricted public post')
        self.assertLess(
            response.content.index(b'Followed post'),
            response.content.index(b'Explore More'),
        )
        self.assertLess(
            response.content.index(b'Explore More'),
            response.content.index(b'Public explore post'),
        )
        self.assertContains(response, f'id="feed-post-{followed_post.id}"')
        self.assertContains(response, f'id="feed-post-{public_post.id}"')

    def test_chat_list_shows_unread_count_until_conversation_is_opened(self):
        Message.objects.create(
            sender=self.owner,
            receiver=self.viewer,
            body='Unread message',
        )
        Message.objects.create(
            sender=self.viewer,
            receiver=self.owner,
            body='Reply',
        )
        request = self.factory.get(reverse('chat_mate'))
        request.session = {'user_id': self.viewer.user_id}

        chat_list_response = talk_view(request)

        self.assertEqual(chat_list_response.status_code, 200)
        self.assertContains(chat_list_response, '1 unread · Open to see')
        self.assertContains(chat_list_response, 'class="recent-unread-id"')
        self.assertContains(chat_list_response, f'@{self.owner.user_id}')

        open_chat_request = self.factory.get(
            reverse('personal_chat', args=[self.owner.user_id]),
        )
        open_chat_request.session = {'user_id': self.viewer.user_id}
        personal_chat(open_chat_request, self.owner.user_id)

        chat_list_response = talk_view(request)
        self.assertNotContains(chat_list_response, 'unread · Open to see')
        self.assertNotContains(chat_list_response, 'recent-unread-id')

    def test_group_unread_count_is_shown_until_group_chat_is_opened(self):
        group = Group.objects.create(name='Moon Group', created_by=self.viewer)
        group.members.set([self.viewer, self.owner])
        GroupMessage.objects.create(
            group=group,
            sender=self.owner,
            body='New group message',
        )
        request = self.factory.get(reverse('chat_mate'))
        request.session = {'user_id': self.viewer.user_id}

        chat_list_response = talk_view(request)

        self.assertContains(chat_list_response, 'Moon Group')
        self.assertContains(chat_list_response, '1 unread · Open to see')

        group_chat_request = self.factory.get(
            reverse('group_chat', args=[str(group.id)]),
        )
        group_chat_request.session = {'user_id': self.viewer.user_id}
        group_chat_response = group_chat_view(group_chat_request, str(group.id))

        self.assertEqual(group_chat_response.status_code, 200)
        self.assertTrue(
            GroupReadState.objects.filter(group=group, user=self.viewer).exists(),
        )
        self.assertContains(group_chat_response, 'chatBox.scrollTop = chatBox.scrollHeight')

        chat_list_response = talk_view(request)
        self.assertNotContains(chat_list_response, 'unread · Open to see')

    def test_feed_chat_indicator_includes_unread_group_messages(self):
        group = Group.objects.create(name='Moon Group', created_by=self.viewer)
        group.members.set([self.viewer, self.owner])
        GroupMessage.objects.create(
            group=group,
            sender=self.owner,
            body='Unread group message',
        )
        request = self.factory.get(reverse('tm_feed_area'))
        request.session = {'user_id': self.viewer.user_id}

        response = tm_feed_area_view(request)

        self.assertContains(response, 'aria-label="1 unread messages"')
        self.assertContains(response, 'chat-unread-dot')

    @patch('core.views.random.shuffle', side_effect=lambda posts: None)
    def test_feed_order_changes_on_revisit_and_response_is_not_cached(self, _shuffle):
        first_post = UserPost.objects.create(author=self.viewer)
        second_post = UserPost.objects.create(author=self.viewer)
        previous_ids = [
            str(post.id)
            for post in UserPost.objects.filter(author=self.viewer).order_by('-created_at')
        ]
        request = self.factory.get(reverse('tm_feed_area'))
        request.session = {
            'user_id': self.viewer.user_id,
            'feed_post_order': previous_ids,
            'feed_post_order_user': self.viewer.user_id,
        }

        response = tm_feed_area_view(request)

        self.assertEqual(response.status_code, 200)
        current_ids = request.session['feed_post_order']
        self.assertNotEqual(current_ids, previous_ids)
        self.assertEqual(set(current_ids), {str(first_post.id), str(second_post.id)})
        self.assertEqual(response['Cache-Control'], 'private, no-store')

    def test_disabled_post_rejects_star_details_and_giving_stars(self):
        post = UserPost.objects.create(author=self.owner, allow_stars=False)
        details_request = self.factory.get(
            reverse('post_star_details', args=[post.id]),
        )
        details_request.session = {'user_id': self.viewer.user_id}
        give_request = self.factory.post(
            reverse('give_star'),
            data=json.dumps({'post_id': str(post.id)}),
            content_type='application/json',
        )
        give_request.session = {'user_id': self.viewer.user_id}

        details_response = post_star_details(details_request, str(post.id))
        give_response = give_star_view(give_request)

        self.assertEqual(details_response.status_code, 404)
        self.assertEqual(give_response.status_code, 403)

    def test_give_star_caps_each_user_at_five(self):
        post = UserPost.objects.create(author=self.owner, allow_stars=True)
        PostStar.objects.create(post=post, user=self.viewer, stars_given=5)
        request = self.factory.post(
            reverse('give_star'),
            data=json.dumps({'post_id': str(post.id)}),
            content_type='application/json',
        )
        request.session = {'user_id': self.viewer.user_id}

        response = give_star_view(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)['status'], 'limit_reached')

    def test_giving_star_notifies_post_owner_with_current_star_total(self):
        post = UserPost.objects.create(author=self.owner, allow_stars=True)
        request = self.factory.post(
            reverse('give_star'),
            data=json.dumps({'post_id': str(post.id)}),
            content_type='application/json',
        )
        request.session = {'user_id': self.viewer.user_id}

        response = give_star_view(request)
        notification = Notification.objects.get(
            user_id=self.owner.user_id,
            display_id=self.viewer.user_id,
            notification_type='POST_STAR',
            sender_id=str(post.id),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)['user_stars'], 1)
        self.assertIn('1 star ', notification.message)

    def test_watch_comments_endpoint_returns_comments_for_post(self):
        post = UserPost.objects.create(author=self.owner)
        PostComment.objects.create(
            post=post,
            author=self.viewer,
            text='A watch-page comment',
        )
        request = self.factory.get(reverse('fetch_comments', args=[post.id]))
        request.session = {'user_id': self.viewer.user_id}

        response = fetch_video_comments(request, str(post.id))

        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual(payload['status'], 'success')
        self.assertEqual(
            payload['comments'],
            [{'user': self.viewer.user_id, 'text': 'A watch-page comment'}],
        )

    def test_post_likes_endpoint_lists_users_and_enforces_like_privacy(self):
        post = UserPost.objects.create(author=self.owner)
        post.likes.add(self.viewer)
        legacy_user = self._create_user('legacy-liker')
        PostLike.objects.create(post=post, user=legacy_user)
        request = self.factory.get(reverse('post_likes', args=[post.id]))
        request.session = {'user_id': self.owner.user_id}

        response = post_likes_view(request, str(post.id))

        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual(set(payload['liked_by']), {self.viewer.user_id, legacy_user.user_id})
        self.assertEqual(payload['likes_count'], 2)

        self.owner.who_can_see_like = 'no_one'
        self.owner.save()
        request.session = {'user_id': self.viewer.user_id}
        denied_response = post_likes_view(request, str(post.id))
        self.assertEqual(denied_response.status_code, 403)

    def test_toggle_like_records_user_for_long_press_likes_list(self):
        post = UserPost.objects.create(author=self.owner)
        toggle_request = self.factory.post(
            reverse('toggle_like'),
            data=json.dumps({'post_id': str(post.id)}),
            content_type='application/json',
        )
        toggle_request.session = {'user_id': self.viewer.user_id}

        toggle_response = toggle_like_view(toggle_request)
        likes_request = self.factory.get(reverse('post_likes', args=[post.id]))
        likes_request.session = {'user_id': self.viewer.user_id}
        likes_response = post_likes_view(likes_request, str(post.id))

        self.assertEqual(toggle_response.status_code, 200)
        self.assertEqual(json.loads(toggle_response.content)['liked'], True)
        self.assertEqual(likes_response.status_code, 200)
        self.assertEqual(
            json.loads(likes_response.content)['liked_by'],
            [self.viewer.user_id],
        )
        self.assertTrue(Notification.objects.filter(
            user_id=self.owner.user_id,
            display_id=self.viewer.user_id,
            notification_type='POST_LIKE',
            sender_id=str(post.id),
        ).exists())

    def test_watch_like_and_comment_notify_post_owner(self):
        post = UserPost.objects.create(author=self.owner)
        like_request = self.factory.post(
            reverse('toggle_video_like', args=[str(post.id)]),
        )
        like_request.session = {'user_id': self.viewer.user_id}
        like_response = toggle_video_like(like_request, str(post.id))

        comment_request = self.factory.post(
            reverse('add_video_comment', args=[str(post.id)]),
            data=json.dumps({'comment_text': 'Watch comment'}),
            content_type='application/json',
        )
        comment_request.session = {'user_id': self.viewer.user_id}
        comment_response = add_video_comment(comment_request, str(post.id))

        self.assertEqual(like_response.status_code, 200)
        self.assertEqual(comment_response.status_code, 200)
        self.assertTrue(Notification.objects.filter(
            user_id=self.owner.user_id,
            display_id=self.viewer.user_id,
            notification_type='POST_LIKE',
            sender_id=str(post.id),
        ).exists())
        self.assertTrue(Notification.objects.filter(
            user_id=self.owner.user_id,
            display_id=self.viewer.user_id,
            notification_type='POST_COMMENT',
            sender_id=str(post.id),
        ).exists())

    @patch('core.views.UserPost.objects.create')
    def test_final_post_saves_the_allow_stars_choice(self, create_post):
        requests = [
            self.factory.post(
                reverse('save_final_post'),
                {
                    'image_data': 'data:image/jpeg;base64,aGVsbG8=',
                    'allow_stars': 'false',
                },
            ),
            self.factory.post(
                reverse('save_final_post'),
                {'image_data': 'data:image/jpeg;base64,aGVsbG8='},
            ),
        ]
        for request in requests:
            request.session = {'user_id': self.owner.user_id}
            response = save_final_post(request)
            self.assertEqual(response.status_code, 200)

        self.assertFalse(create_post.call_args_list[0].kwargs['allow_stars'])
        self.assertTrue(create_post.call_args_list[1].kwargs['allow_stars'])


class PersonalMessageActionTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.viewer = self._create_user('message-owner')
        self.owner = self._create_user('message-recipient')
        self.other = self._create_user('forward-recipient')

    def _create_user(self, user_id):
        return UserProfile.objects.create(
            first_name=user_id,
            last_name='User',
            user_id=user_id,
            password='test',
            contact_method='email',
            gender='other',
            address_line_1='x',
            city='y',
            zip_code='00000',
            country='z',
        )

    def _post_as_viewer(self, route_name, values):
        request = self.factory.post(reverse(route_name), values)
        request.session = {'user_id': self.viewer.user_id}
        return request

    def test_sent_text_can_be_edited_resent_and_forwarded(self):
        original = Message.objects.create(
            sender=self.viewer,
            receiver=self.owner,
            body='Original text',
        )

        edit_response = edit_personal_chat_message(self._post_as_viewer(
            'edit_personal_chat_message',
            {
                'msg_id': str(original.id),
                'receiver_id': self.owner.user_id,
                'message': 'Edited text',
            },
        ))
        self.assertEqual(edit_response.status_code, 200)
        original.refresh_from_db()
        self.assertEqual(original.body, 'Edited text')

        resend_response = duplicate_personal_chat_message(self._post_as_viewer(
            'duplicate_personal_chat_message',
            {
                'msg_id': str(original.id),
                'receiver_id': self.owner.user_id,
                'target_user_id': self.owner.user_id,
                'action': 'resend',
            },
        ))
        forward_response = duplicate_personal_chat_message(self._post_as_viewer(
            'duplicate_personal_chat_message',
            {
                'msg_id': str(original.id),
                'receiver_id': self.owner.user_id,
                'target_user_id': self.other.user_id,
                'action': 'forward',
            },
        ))

        self.assertEqual(resend_response.status_code, 200)
        self.assertEqual(forward_response.status_code, 200)
        self.assertEqual(Message.objects.filter(
            sender=self.viewer,
            receiver=self.owner,
            body='Edited text',
        ).count(), 2)
        self.assertTrue(Message.objects.filter(
            sender=self.viewer,
            receiver=self.other,
            body='Edited text',
        ).exists())

    def test_received_message_cannot_be_edited_or_unsent_but_can_be_stored(self):
        incoming = Message.objects.create(
            sender=self.owner,
            receiver=self.viewer,
            body='Incoming text',
        )
        values = {
            'msg_id': str(incoming.id),
            'receiver_id': self.owner.user_id,
        }

        edit_response = edit_personal_chat_message(self._post_as_viewer(
            'edit_personal_chat_message',
            {**values, 'message': 'Not allowed'},
        ))
        save_response = toggle_save_chat_message(self._post_as_viewer(
            'toggle_save_chat_message',
            values,
        ))
        unsend_response = unsent_message_view(self._post_as_viewer(
            'unsent_message',
            values,
        ))

        self.assertEqual(edit_response.status_code, 403)
        self.assertEqual(save_response.status_code, 200)
        self.assertEqual(unsend_response.status_code, 403)
        incoming.refresh_from_db()
        self.assertEqual(incoming.body, 'Incoming text')
        self.assertTrue(SavedChatMessage.objects.filter(
            user=self.viewer,
            message=incoming,
        ).exists())

    def test_received_message_can_be_resent_forwarded_and_stored_by_sender(self):
        incoming = Message.objects.create(
            sender=self.owner,
            receiver=self.viewer,
            body='Send this back from me',
        )
        resend_response = duplicate_personal_chat_message(self._post_as_viewer(
            'duplicate_personal_chat_message',
            {
                'msg_id': str(incoming.id),
                'receiver_id': self.owner.user_id,
                'target_user_id': self.owner.user_id,
                'action': 'resend',
            },
        ))
        forward_response = duplicate_personal_chat_message(self._post_as_viewer(
            'duplicate_personal_chat_message',
            {
                'msg_id': str(incoming.id),
                'receiver_id': self.owner.user_id,
                'target_user_id': self.other.user_id,
                'action': 'forward',
            },
        ))
        save_response = toggle_save_chat_message(self._post_as_viewer(
            'toggle_save_chat_message',
            {
                'msg_id': str(incoming.id),
                'receiver_id': self.owner.user_id,
            },
        ))
        settings_request = self.factory.get(
            reverse('personal_chat_settings', args=[self.owner.user_id]),
        )
        settings_request.session = {'user_id': self.viewer.user_id}
        settings_response = personal_chat_setting_view(
            settings_request,
            self.owner.user_id,
        )

        self.assertEqual(resend_response.status_code, 200)
        self.assertEqual(forward_response.status_code, 200)
        self.assertEqual(save_response.status_code, 200)
        self.assertTrue(Message.objects.filter(
            sender=self.viewer,
            receiver=self.owner,
            body='Send this back from me',
        ).exists())
        self.assertTrue(Message.objects.filter(
            sender=self.viewer,
            receiver=self.other,
            body='Send this back from me',
        ).exists())
        self.assertContains(settings_response, 'Stored Messages · They sent you')
        self.assertContains(settings_response, 'Send this back from me')

    def test_store_message_appears_in_that_chat_settings(self):
        message = Message.objects.create(
            sender=self.viewer,
            receiver=self.owner,
            body='Keep this note',
        )
        save_response = toggle_save_chat_message(self._post_as_viewer(
            'toggle_save_chat_message',
            {
                'msg_id': str(message.id),
                'receiver_id': self.owner.user_id,
            },
        ))
        settings_request = self.factory.get(
            reverse('personal_chat_settings', args=[self.owner.user_id]),
        )
        settings_request.session = {'user_id': self.viewer.user_id}
        settings_response = personal_chat_setting_view(
            settings_request,
            self.owner.user_id,
        )

        self.assertEqual(save_response.status_code, 200)
        self.assertContains(settings_response, 'Stored Messages')
        self.assertContains(settings_response, 'Keep this note')
        self.assertContains(
            settings_response,
            f'/personal_chat/{self.owner.user_id}/#message-{message.id}',
        )


class HiddenPersonalChatTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.hider = self._create_user('hide-owner')
        self.partner = self._create_user('hide-partner')
        Message.objects.create(
            sender=self.hider,
            receiver=self.partner,
            body='Existing conversation',
        )

    def _create_user(self, user_id):
        return UserProfile.objects.create(
            first_name=user_id,
            last_name='User',
            user_id=user_id,
            password='test',
            contact_method='email',
            gender='other',
            address_line_1='x',
            city='y',
            zip_code='00000',
            country='z',
        )

    def _hide(self, user, partner, code='private-code'):
        request = self.factory.post(
            reverse('hide_personal_chat', args=[partner.user_id]),
            {'hide_code': code},
        )
        request.session = {'user_id': user.user_id}
        return hide_personal_chat(request, partner.user_id)

    def _unhide(self, user, partner):
        request = self.factory.post(
            reverse('unhide_personal_chat', args=[partner.user_id]),
        )
        request.session = {'user_id': user.user_id}
        return unhide_personal_chat(request, partner.user_id)

    def test_hiding_keeps_chat_in_both_lists_without_showing_messages(self):
        response = self._hide(self.hider, self.partner)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(HiddenPersonalChat.objects.filter(owner=self.hider).exists())
        for user, hidden_partner in (
            (self.hider, self.partner),
            (self.partner, self.hider),
        ):
            request = self.factory.get(reverse('chat_mate'))
            request.session = {'user_id': user.user_id}
            list_response = talk_view(request)
            self.assertContains(
                list_response,
                f'/personal_chat/{hidden_partner.user_id}/',
            )
            self.assertContains(list_response, 'Hidden chat · Enter code to view')
            self.assertNotContains(list_response, 'Existing conversation')

        locked_chat_request = self.factory.get(
            reverse('personal_chat', args=[self.partner.user_id]),
        )
        locked_chat_request.session = {'user_id': self.hider.user_id}
        locked_chat_response = personal_chat(locked_chat_request, self.partner.user_id)
        self.assertContains(locked_chat_response, 'Enter the passcode')
        self.assertNotContains(locked_chat_response, 'Existing conversation')

        duplicate_response = self._hide(self.partner, self.hider)
        self.assertEqual(duplicate_response.status_code, 409)

    def test_correct_code_opens_chat_once_per_visit_and_requires_code_for_both_users(self):
        self._hide(self.hider, self.partner)
        hidden_chat = HiddenPersonalChat.objects.get(owner=self.hider)
        hidden_chat.is_unlocked = True
        hidden_chat.save()
        partner_session = {'user_id': self.partner.user_id}
        request = self.factory.post(
            reverse('personal_chat', args=[self.hider.user_id]),
            {'hide_code': 'private-code'},
        )
        request.session = partner_session

        unlock_response = personal_chat(request, self.hider.user_id)

        self.assertEqual(unlock_response.status_code, 302)
        opened_request = self.factory.get(
            reverse('personal_chat', args=[self.hider.user_id]),
        )
        opened_request.session = partner_session
        opened_response = personal_chat(opened_request, self.hider.user_id)
        self.assertEqual(opened_response.status_code, 200)
        self.assertEqual(opened_response['Cache-Control'], 'no-store, private')
        self.assertContains(opened_response, 'Existing conversation')

        send_request = self.factory.post(
            reverse('personal_chat', args=[self.hider.user_id]),
            {'message': 'Reply while unlocked'},
        )
        send_request.session = partner_session
        send_response = personal_chat(send_request, self.hider.user_id)
        self.assertEqual(send_response.status_code, 302)

        after_send_request = self.factory.get(
            reverse('personal_chat', args=[self.hider.user_id]),
        )
        after_send_request.session = partner_session
        after_send_response = personal_chat(after_send_request, self.hider.user_id)
        self.assertContains(after_send_response, 'Reply while unlocked')

        reopened_request = self.factory.get(
            reverse('personal_chat', args=[self.hider.user_id]),
        )
        reopened_request.session = partner_session
        reopened_response = personal_chat(reopened_request, self.hider.user_id)
        self.assertContains(reopened_response, 'Enter the passcode')

        hider_request = self.factory.get(
            reverse('personal_chat', args=[self.partner.user_id]),
        )
        hider_request.session = {'user_id': self.hider.user_id}
        hider_response = personal_chat(hider_request, self.partner.user_id)
        self.assertContains(hider_response, 'Enter the passcode')
        self.assertEqual(self._hide(self.partner, self.hider).status_code, 409)

    def test_hidden_chat_stays_listed_if_all_messages_are_deleted(self):
        self._hide(self.hider, self.partner)
        Message.objects.filter(
            Q(sender=self.hider, receiver=self.partner)
            | Q(sender=self.partner, receiver=self.hider),
        ).delete()
        request = self.factory.get(reverse('chat_mate'))
        request.session = {'user_id': self.hider.user_id}

        response = talk_view(request)

        self.assertContains(
            response,
            f'/personal_chat/{self.partner.user_id}/',
        )
        self.assertContains(response, 'Hidden chat · Enter code to view')

    def test_wrong_code_attempts_are_throttled(self):
        self._hide(self.hider, self.partner)
        session = {'user_id': self.partner.user_id}
        for _ in range(5):
            request = self.factory.post(
                reverse('personal_chat', args=[self.hider.user_id]),
                {'hide_code': 'incorrect'},
            )
            request.session = session
            response = personal_chat(request, self.hider.user_id)

        self.assertContains(response, 'Too many incorrect codes')
        correct_request = self.factory.post(
            reverse('personal_chat', args=[self.hider.user_id]),
            {'hide_code': 'private-code'},
        )
        correct_request.session = session
        throttled_response = personal_chat(correct_request, self.hider.user_id)
        self.assertContains(throttled_response, 'Too many incorrect codes')
        self.assertFalse(HiddenPersonalChat.objects.get(owner=self.hider).is_unlocked)

    def test_only_hider_can_unhide(self):
        self._hide(self.hider, self.partner)

        forbidden_response = self._unhide(self.partner, self.hider)

        self.assertEqual(forbidden_response.status_code, 403)
        self.assertTrue(HiddenPersonalChat.objects.filter(owner=self.hider).exists())
        owner_response = self._unhide(self.hider, self.partner)
        self.assertEqual(owner_response.status_code, 200)
        self.assertFalse(HiddenPersonalChat.objects.exists())

        chat_request = self.factory.get(
            reverse('personal_chat', args=[self.partner.user_id]),
        )
        chat_request.session = {'user_id': self.hider.user_id}
        chat_response = personal_chat(chat_request, self.partner.user_id)
        self.assertContains(chat_response, 'Existing conversation')


class VoiceNoteTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user = UserProfile.objects.create(
            first_name='Voice',
            last_name='User',
            user_id='voice-user',
            password='test',
            contact_method='email',
            gender='other',
            address_line_1='x',
            city='y',
            zip_code='00000',
            country='z',
        )

    @patch('core.views.VoiceNote.objects.create')
    def test_authenticated_voice_upload_is_saved(self, create_voice):
        audio = SimpleUploadedFile(
            'voice.webm',
            b'audio-bytes',
            content_type='audio/webm',
        )
        request = self.factory.post(
            reverse('save_voice_note'),
            {'audio': audio},
        )
        request.session = {'user_id': self.user.user_id}

        response = save_voice_note(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)['status'], 'success')
        create_voice.assert_called_once()
        self.assertEqual(create_voice.call_args.kwargs['user'], self.user)
        saved_audio = create_voice.call_args.kwargs['audio_file']
        self.assertEqual(saved_audio.name, audio.name)
        self.assertEqual(saved_audio.content_type, audio.content_type)

    def test_voice_notes_page_requires_login_and_displays_empty_state(self):
        anonymous_request = self.factory.get(reverse('listen_voice'))
        anonymous_request.session = {}
        self.assertEqual(voice_search_view(anonymous_request).status_code, 302)

        request = self.factory.get(reverse('listen_voice'))
        request.session = {'user_id': self.user.user_id}
        response = voice_search_view(request)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'No voice notes yet')

    @patch('core.views.VoiceNote.objects.select_related')
    def test_voice_list_hides_private_and_blocked_users_until_access_is_allowed(
        self,
        select_related,
    ):
        private_owner = UserProfile.objects.create(
            first_name='Private',
            last_name='Owner',
            user_id='private-voice-owner',
            password='test',
            contact_method='email',
            gender='other',
            address_line_1='x',
            city='y',
            zip_code='00000',
            country='z',
            is_private=True,
        )
        blocked_owner = UserProfile.objects.create(
            first_name='Blocked',
            last_name='Owner',
            user_id='blocked-voice-owner',
            password='test',
            contact_method='email',
            gender='other',
            address_line_1='x',
            city='y',
            zip_code='00000',
            country='z',
        )
        voices = [
            SimpleNamespace(
                id='private-voice',
                user=private_owner,
                created_at=None,
                audio_file=SimpleNamespace(url='/media/private.webm'),
            ),
            SimpleNamespace(
                id='blocked-voice',
                user=blocked_owner,
                created_at=None,
                audio_file=SimpleNamespace(url='/media/blocked.webm'),
            ),
            SimpleNamespace(
                id='own-voice',
                user=self.user,
                created_at=None,
                audio_file=SimpleNamespace(url='/media/own.webm'),
            ),
        ]
        select_related.return_value.all.return_value = voices
        self.user.blocked_users.add(blocked_owner)

        def get_voice_page():
            request = self.factory.get(reverse('listen_voice'))
            request.session = {'user_id': self.user.user_id}
            return voice_search_view(request)

        response = get_voice_page()
        self.assertNotContains(response, 'private-voice-owner')
        self.assertNotContains(response, 'blocked-voice-owner')
        self.assertContains(response, 'voice-user')
        self.assertNotContains(response, '/media/private.webm')
        self.assertNotContains(response, '/media/blocked.webm')

        follower_following.objects.create(
            follower_id=self.user.user_id,
            following_id=private_owner.user_id,
        )
        follower_following.objects.create(
            follower_id=private_owner.user_id,
            following_id=self.user.user_id,
        )
        response = get_voice_page()
        self.assertContains(response, 'private-voice-owner')
        self.assertContains(response, '/media/private.webm')

        self.user.blocked_users.remove(blocked_owner)
        blocked_owner.blocked_users.add(self.user)
        response = get_voice_page()
        self.assertNotContains(response, 'blocked-voice-owner')
        self.assertNotContains(response, '/media/blocked.webm')

    @patch('core.views.VoiceNote.objects.filter')
    def test_profile_radio_tab_loads_only_profile_owners_voice_notes(self, filter_voice_notes):
        voice = SimpleNamespace(
            user=self.user,
            created_at=None,
            audio_file=SimpleNamespace(url='/media/voice_notes/mine.webm'),
        )
        filter_voice_notes.return_value.order_by.return_value = [voice]
        request = self.factory.get(reverse('tm_profile', args=[self.user.user_id]))
        request.session = {'user_id': self.user.user_id}

        response = profile_view(request, self.user.user_id)

        self.assertEqual(response.status_code, 200)
        filter_voice_notes.assert_called_once_with(user=self.user)
        self.assertContains(response, '/media/voice_notes/mine.webm')
        self.assertNotContains(response, 'No voice notes posted on this profile yet.')

    @patch('core.views.random.shuffle', side_effect=lambda items: None)
    @patch('core.views.VoiceNote.objects.select_related')
    def test_voice_list_shuffles_on_revisit_and_disables_cache(self, select_related, _shuffle):
        voices = [
            SimpleNamespace(
                id='voice-a',
                user=self.user,
                created_at=None,
                audio_file=SimpleNamespace(url='/media/a.webm'),
            ),
            SimpleNamespace(
                id='voice-b',
                user=self.user,
                created_at=None,
                audio_file=SimpleNamespace(url='/media/b.webm'),
            ),
        ]
        select_related.return_value.all.return_value = voices
        request = self.factory.get(reverse('listen_voice'))
        request.session = {
            'user_id': self.user.user_id,
            'voice_note_order': ['voice-a', 'voice-b'],
            'voice_note_order_user': self.user.user_id,
        }

        response = voice_search_view(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(request.session['voice_note_order'], ['voice-b', 'voice-a'])
        self.assertEqual(response['Cache-Control'], 'private, no-store')

    @patch('core.views.random.shuffle', side_effect=lambda items: None)
    def test_watch_video_order_changes_on_revisit(self, _shuffle):
        first_video = UserPost.objects.create(author=self.user, media_type='video')
        second_video = UserPost.objects.create(author=self.user, media_type='video')
        previous_ids = [
            str(post.id)
            for post in UserPost.objects.filter(author=self.user).order_by('-created_at')
        ]
        request = self.factory.get(reverse('watch_show'))
        request.session = {
            'user_id': self.user.user_id,
            'watch_post_order': previous_ids,
            'watch_post_order_user': self.user.user_id,
        }

        response = watch_view(request)

        self.assertEqual(response.status_code, 200)
        self.assertNotEqual(request.session['watch_post_order'], previous_ids)
        self.assertEqual(
            set(request.session['watch_post_order']),
            {str(first_video.id), str(second_video.id)},
        )
        self.assertEqual(response['Cache-Control'], 'private, no-store')


class MentionBackTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.viewer = UserProfile.objects.create(
            first_name='Viewer',
            last_name='User',
            user_id='viewer',
            password='test',
            contact_method='email',
            gender='other',
            address_line_1='x',
            city='y',
            zip_code='00000',
            country='z',
        )
        self.author = UserProfile.objects.create(
            first_name='Author',
            last_name='User',
            user_id='author',
            password='test',
            contact_method='email',
            gender='other',
            address_line_1='x',
            city='y',
            zip_code='00000',
            country='z',
        )

    def test_viewed_story_mentions_return_story_author(self):
        story = Story.objects.create(
            author=self.author,
            story_media=SimpleUploadedFile('story.jpg', b'data', content_type='image/jpeg'),
            media_type='image',
            mentions=['viewer'],
        )
        story.viewers.add(self.viewer)

        mention_back_users = get_mention_back_users_from_viewed_stories(self.viewer.user_id)

        self.assertEqual(mention_back_users, ['author'])

    def test_merge_mention_back_users_combines_session_and_viewed_story_ids(self):
        story = Story.objects.create(
            author=self.author,
            story_media=SimpleUploadedFile('story.jpg', b'data', content_type='image/jpeg'),
            media_type='image',
            mentions=['viewer'],
        )
        story.viewers.add(self.viewer)

        request = self.factory.post('/dummy')
        request.session = self.client.session
        request.session['mention_back_users'] = ['other-user']
        request.session.save()

        merged = merge_mention_back_users(request, self.viewer.user_id, ['manual-user'])

        self.assertEqual(merged, ['manual-user', 'other-user', 'author'])

    def test_story_mentions_are_validated_and_notify_the_mentioned_user(self):
        self.assertEqual(
            _normalize_story_mentions('author', ['viewer', 'missing', 'viewer', 'author']),
            ['viewer'],
        )

        with tempfile.TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            request = self.factory.post(
                '/upload_story_url/',
                data={
                    'story_file': SimpleUploadedFile(
                        'story.webm',
                        b'story media',
                        content_type='video/webm',
                    ),
                    'mentions': json.dumps(['viewer']),
                    'music_data': json.dumps({
                        'title': 'Selected track',
                        'artist': 'Selected artist',
                        'preview': 'https://example.com/preview.mp3',
                        'start': 7.5,
                        'duration': 20,
                    }),
                    'music_embedded': '1',
                },
            )
            request.session = {'user_id': self.author.user_id}
            with patch('core.views.follower_following.objects.filter') as follower_filter:
                follower_filter.return_value.values_list.return_value = []
                response = upload_story(request)

            self.assertEqual(response.status_code, 200)
            story = Story.objects.get(author=self.author, music_title='Selected track')
            self.assertEqual(story.music_start_seconds, 7.5)
            self.assertEqual(story.music_duration_seconds, 20)
            self.assertTrue(story.music_embedded)
            self.assertEqual(story.media_type, 'video')
            memory = StoryMemory.objects.get(original_story=story)
            self.assertTrue(memory.music_embedded)
            self.assertTrue(Notification.objects.filter(
                user_id=self.viewer.user_id,
                notification_type='STORY_MENTION',
            ).exists())

    def test_mentioned_user_can_add_story_to_their_own_stories(self):
        with tempfile.TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            original = Story.objects.create(
                author=self.author,
                story_media=SimpleUploadedFile(
                    'story.webm',
                    b'animated story',
                    content_type='video/webm',
                ),
                media_type='video',
                mentions=[self.viewer.user_id],
            )
            request = self.factory.post(f'/add_story_to_yours/{original.id}/')
            request.session = {'user_id': self.viewer.user_id}

            with patch('core.views.follower_following.objects.filter') as follower_filter:
                follower_filter.return_value.values_list.return_value = []
                response = add_story_to_yours(request, str(original.id))

            result = json.loads(response.content)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(result['status'], 'success')
            copied_story = Story.objects.filter(author=self.viewer).order_by('-created_at').first()
            self.assertIsNotNone(copied_story)
            self.assertEqual(copied_story.author, self.viewer)
            self.assertEqual(copied_story.media_type, 'video')
            self.assertEqual(copied_story.mentions, [])
            with copied_story.story_media.open('rb') as copied_media:
                self.assertEqual(copied_media.read(), b'animated story')


class _FakeSession(dict):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.expiry = None
        self.flushed = False

    def set_expiry(self, value):
        self.expiry = value

    def flush(self):
        self.clear()
        self.flushed = True


class _EmptyQS(list):
    def values_list(self, *args, **kwargs):
        return []

    def order_by(self, *args, **kwargs):
        return self

    def distinct(self):
        return self

    def select_related(self, *args, **kwargs):
        return self

    def prefetch_related(self, *args, **kwargs):
        return self

    def count(self):
        return len(self)

    def first(self):
        return self[0] if self else None


class AutoLoginRedirectTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user_one = SimpleNamespace(
            user_id='moon_one1',
            first_name='Moon',
            last_name='One',
            profile_picture=SimpleNamespace(url='/static/TMimage1/dd.png'),
            password=hash_password('secret123'),
            two_factor_auth=False,
            former_user_ids=[],
        )
        self.user_two = SimpleNamespace(
            user_id='moon_two2',
            first_name='Moon',
            last_name='Two',
            profile_picture=SimpleNamespace(url='/static/TMimage1/dd.png'),
            password=hash_password('secret456'),
            two_factor_auth=False,
            former_user_ids=[],
        )

    def _filter_profiles(self, **kwargs):
        u_id = kwargs.get('user_id')
        for candidate in (self.user_one, self.user_two):
            if candidate.user_id == u_id:
                return _EmptyQS([candidate])
        return _EmptyQS()

    def test_logged_in_user_redirects_from_tm_enters_and_root_to_feed(self):
        with patch('core.views.UserProfile.objects.filter', side_effect=self._filter_profiles):
            request = self.factory.get('/tm_enters/')
            request.session = _FakeSession({'user_id': 'moon_one1'})
            response = tm_enters_view(request)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.url, '/tm_feed_area/')
            self.assertEqual(request.session.expiry, settings.SESSION_COOKIE_AGE)

            root_request = self.factory.get('/')
            root_request.session = _FakeSession({'user_id': 'moon_one1'})
            root_response = login_signup_page(root_request)
            self.assertEqual(root_response.status_code, 302)
            self.assertEqual(root_response.url, '/tm_feed_area/')

            manual_request = self.factory.get('/tm_enters/?manual=1')
            manual_request.session = _FakeSession({'user_id': 'moon_one1'})
            manual_response = tm_enters_view(manual_request)
            self.assertEqual(manual_response.status_code, 200)
            self.assertIn(b'<title>Animated Login Card</title>', manual_response.content)

    def test_switching_or_logging_in_second_account_updates_active_session_to_latest_account(self):
        with patch('core.views.UserProfile.objects.filter', side_effect=self._filter_profiles), \
             patch('core.views.UserProfile.objects.get', return_value=self.user_two):
            login_request = self.factory.post(
                '/handle_account/',
                {'action_type': 'login', 'username': 'moon_two2', 'password': 'secret456'},
            )
            login_request.session = _FakeSession({'user_id': 'moon_one1'})
            login_response = handle_account_view(login_request)
            login_payload = json.loads(login_response.content)
            self.assertEqual(login_response.status_code, 200)
            self.assertEqual(login_payload['status'], 'success')
            self.assertEqual(login_payload['url'], '/tm_feed_area/')
            self.assertEqual(login_request.session['user_id'], 'moon_two2')
            self.assertEqual(login_request.session.expiry, settings.SESSION_COOKIE_AGE)

            switch_request = self.factory.post(
                '/switch_account/',
                data=json.dumps({'user_id': 'moon_two2'}),
                content_type='application/json',
            )
            switch_request.session = _FakeSession({'user_id': 'moon_one1'})
            switch_response = switch_account_view(switch_request)
            switch_payload = json.loads(switch_response.content)
            self.assertEqual(switch_response.status_code, 200)
            self.assertEqual(switch_payload['user_id'], 'moon_two2')
            self.assertEqual(switch_request.session['user_id'], 'moon_two2')
            self.assertEqual(switch_request.session.expiry, settings.SESSION_COOKIE_AGE)

            reopen_request = self.factory.get('/tm_enters/')
            reopen_request.session = switch_request.session
            reopen_response = tm_enters_view(reopen_request)
            self.assertEqual(reopen_response.status_code, 302)
            self.assertEqual(reopen_response.url, '/tm_feed_area/')
            self.assertEqual(reopen_request.session['user_id'], 'moon_two2')

    def test_go_off_logout_flushes_session_and_returns_logged_out_flag(self):
        get_request = self.factory.get('/go_to_off/')
        get_request.session = _FakeSession({'user_id': 'moon_two2'})
        get_response = go_off_view(get_request)
        self.assertEqual(get_response.status_code, 200)
        self.assertIn(b'const CURRENT_USER_ID = "moon_two2";', get_response.content)
        self.assertIn(b'moon_explicit_logout', get_response.content)

        with patch('core.views.UserProfile.objects.get', return_value=self.user_two):
            post_request = self.factory.post('/go_to_off/', {'action': 'logout'})
            post_request.session = _FakeSession({'user_id': 'moon_two2'})
            post_response = go_off_view(post_request)
            payload = json.loads(post_response.content)
            self.assertEqual(post_response.status_code, 200)
            self.assertEqual(payload['url'], '/tm_enters/?logged_out=1')
            self.assertTrue(post_request.session.flushed)
            self.assertNotIn('user_id', post_request.session)

    def test_templates_include_last_opened_feed_auto_resume_hooks(self):
        unauth_request = self.factory.get('/tm_enters/')
        unauth_request.session = _FakeSession()
        unauth_response = tm_enters_view(unauth_request)
        self.assertEqual(unauth_response.status_code, 200)
        self.assertEqual(unauth_response.get('Cache-Control'), 'private, no-store')
        self.assertIn(b'autoResumeLastFeedAccount', unauth_response.content)
        self.assertIn(b'moon_last_feed_user', unauth_response.content)
        self.assertIn(b'moon_explicit_logout', unauth_response.content)
        self.assertIn(b'saveActiveDeviceAccount', unauth_response.content)

        empty_filter = lambda *args, **kwargs: _EmptyQS()
        with patch('core.views.UserProfile.objects.filter', side_effect=self._filter_profiles), \
             patch('core.views.SavedPost.objects.filter', side_effect=empty_filter), \
             patch('core.views.follower_following.objects.filter', side_effect=empty_filter), \
             patch('core.views.Story.objects.filter', side_effect=empty_filter), \
             patch('core.views.UserPost.objects.filter', side_effect=empty_filter), \
             patch('core.views.PostLike.objects.filter', side_effect=empty_filter), \
             patch('core.views.Notification.objects.filter', side_effect=empty_filter), \
             patch('core.views.Message.objects.filter', side_effect=empty_filter), \
             patch('core.views.Group.objects.filter', side_effect=empty_filter):
            feed_request = self.factory.get('/tm_feed_area/')
            feed_request.session = _FakeSession({'user_id': 'moon_two2'})
            feed_response = tm_feed_area_view(feed_request)
            self.assertEqual(feed_response.status_code, 200)
            self.assertEqual(feed_response.get('Cache-Control'), 'private, no-store')
            self.assertIn(b'syncLastOpenedFeedAccount', feed_response.content)
            self.assertIn(b'moon_last_feed_user', feed_response.content)


class _FakeGridOut:
    def __init__(self, doc_id, filename, payload, content_type, upload_seq):
        import io
        self._id = doc_id
        self.filename = filename
        self.content_type = content_type
        self.length = len(payload)
        self.upload_seq = upload_seq
        self._buf = io.BytesIO(payload)
        self._closed = False

    def read(self, size=-1):
        return self._buf.read(size)

    def seek(self, offset, whence=0):
        return self._buf.seek(offset, whence)

    def tell(self):
        return self._buf.tell()

    def close(self):
        self._closed = True
        self._buf.close()


class _FakeGridIn:
    def __init__(self, bucket, filename, content_type):
        self._bucket = bucket
        self._filename = filename
        self._content_type = content_type
        self._chunks = []

    def write(self, data):
        self._chunks.append(bytes(data))

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type is None:
            self._bucket._store(self._filename, b''.join(self._chunks), self._content_type)
        return False


class _FakeCursor(list):
    def sort(self, field, direction):
        reverse = direction < 0
        return _FakeCursor(sorted(self, key=lambda d: d.upload_seq, reverse=reverse))

    def limit(self, count):
        return iter(self[:count])


class _FakeGridFSBucket:
    def __init__(self):
        self._docs = []
        self._seq = 0

    def _store(self, filename, payload, content_type):
        self._seq += 1
        self._docs.append({
            '_id': self._seq,
            'filename': filename,
            'payload': payload,
            'content_type': content_type,
            'upload_seq': self._seq,
        })

    def new_file(self, filename, content_type='application/octet-stream'):
        return _FakeGridIn(self, filename, content_type)

    def exists(self, query):
        target = query.get('filename')
        return any(doc['filename'] == target for doc in self._docs)

    def find(self, query):
        target = query.get('filename')
        matches = [
            _FakeGridOut(doc['_id'], doc['filename'], doc['payload'], doc['content_type'], doc['upload_seq'])
            for doc in self._docs
            if doc['filename'] == target
        ]
        return _FakeCursor(matches)

    def delete(self, doc_id):
        self._docs = [doc for doc in self._docs if doc['_id'] != doc_id]


class MongoGridFSStorageTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_gridfs_storage_save_open_delete_and_serve_media_with_range(self):
        bucket = _FakeGridFSBucket()
        with tempfile.TemporaryDirectory() as media_root, \
             override_settings(MEDIA_ROOT=media_root), \
             patch('core.storage._get_gridfs_bucket', return_value=bucket):
            storage = MongoGridFSStorage()
            saved_name = storage.save('profile_pics/avatar.jpg', SimpleUploadedFile('avatar.jpg', b'0123456789abcdef', content_type='image/jpeg'))
            self.assertEqual(saved_name, 'profile_pics/avatar.jpg')
            self.assertTrue(storage.exists(saved_name))
            self.assertEqual(storage.size(saved_name), 16)
            self.assertEqual(storage.url(saved_name), '/media/profile_pics/avatar.jpg')

            with storage.open(saved_name, 'rb') as stored_file:
                self.assertEqual(stored_file.read(), b'0123456789abcdef')

            with patch('core.storage.default_storage', storage):
                full_req = self.factory.get('/media/profile_pics/avatar.jpg')
                full_res = serve_media(full_req, 'profile_pics/avatar.jpg')
                self.assertEqual(full_res.status_code, 200)
                self.assertEqual(b''.join(full_res.streaming_content), b'0123456789abcdef')

                range_req = self.factory.get('/media/profile_pics/avatar.jpg', HTTP_RANGE='bytes=2-5')
                range_res = serve_media(range_req, 'profile_pics/avatar.jpg')
                self.assertEqual(range_res.status_code, 206)
                self.assertEqual(range_res['Content-Range'], 'bytes 2-5/16')
                self.assertEqual(b''.join(range_res.streaming_content), b'2345')

                with self.assertRaises(Http404):
                    serve_media(self.factory.get('/media/../secret'), '../secret')

            storage.delete(saved_name)
            self.assertFalse(storage.exists(saved_name))

    def test_protected_and_download_story_handle_gridfs_and_missing_files_cleanly(self):
        bucket = _FakeGridFSBucket()
        with tempfile.TemporaryDirectory() as media_root, \
             override_settings(MEDIA_ROOT=media_root), \
             patch('core.storage._get_gridfs_bucket', return_value=bucket):
            storage = MongoGridFSStorage()
            storage.save('story_media/live_clip.jpg', SimpleUploadedFile('live_clip.jpg', b'story-bytes', content_type='image/jpeg'))
            stored_file = storage.open('story_media/live_clip.jpg', 'rb')
            story_obj = SimpleNamespace(
                id='507f1f77bcf86cd799439011',
                story_media=stored_file,
                author=SimpleNamespace(user_id='moon_one1'),
            )
            with patch('core.views._get_story_or_404', return_value=story_obj), \
                 patch('core.views._can_view_story', return_value=True), \
                 patch('core.views.UserProfile.objects.filter', return_value=_EmptyQS([SimpleNamespace(user_id='moon_one1')])):
                res_req = self.factory.get('/story_media/507f1f77bcf86cd799439011/')
                res_req.session = _FakeSession({'user_id': 'moon_one1'})
                res = protected_story_media(res_req, '507f1f77bcf86cd799439011')
                self.assertEqual(res.status_code, 200)
                self.assertEqual(b''.join(res.streaming_content), b'story-bytes')

            missing_file = Mock()
            missing_file.name = 'story_media/missing.jpg'
            missing_file.open.side_effect = FileNotFoundError('missing')
            missing_story = SimpleNamespace(
                id='507f1f77bcf86cd799439012',
                story_media=missing_file,
                author=SimpleNamespace(user_id='moon_one1'),
            )
            with patch('core.views._get_story_or_404', return_value=missing_story), \
                 patch('core.views._can_view_story', return_value=True), \
                 patch('core.views.UserProfile.objects.filter', return_value=_EmptyQS([SimpleNamespace(user_id='moon_one1')])):
                res_404_req = self.factory.get('/story_media/507f1f77bcf86cd799439012/')
                res_404_req.session = _FakeSession({'user_id': 'moon_one1'})
                res_404 = protected_story_media(res_404_req, '507f1f77bcf86cd799439012')
                self.assertEqual(res_404.status_code, 404)

            download_handle = storage.open('story_media/live_clip.jpg', 'rb')
            download_story_obj = SimpleNamespace(
                id='507f1f77bcf86cd799439011',
                story_media=download_handle,
            )
            with patch('core.views.Story.objects.get', return_value=download_story_obj):
                dl_req = self.factory.get('/download_story/507f1f77bcf86cd799439011/')
                dl_req.session = _FakeSession({'user_id': 'moon_one1'})
                dl_res = download_story(dl_req, '507f1f77bcf86cd799439011')
                self.assertEqual(dl_res.status_code, 200)
                self.assertEqual(b''.join(dl_res.streaming_content), b'story-bytes')


class ProfileExternalLinkTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_edit_profile_normalizes_and_validates_website_link(self):
        user = SimpleNamespace(
            pk=1,
            user_id='moon_one1',
            first_name='Moon',
            last_name='One',
            email='moon@example.com',
            email_address='moon@example.com',
            phone='9876543210',
            phone_number='9876543210',
            profile_picture=None,
            website_link='',
            social_handle='',
            save=Mock(),
        )
        exclude_qs = Mock()
        exclude_qs.filter.return_value.exists.return_value = False

        with patch('core.views.UserProfile.objects.get', return_value=user), \
             patch('core.views.UserProfile.objects.exclude', return_value=exclude_qs):
            req = self.factory.post('/edit_profile/', {
                'user_id': 'moon_one1',
                'first_name': 'Moon',
                'website_link': 'instagram.com/moon_one1',
            })
            req.session = _FakeSession({'user_id': 'moon_one1'})
            res = edit_profile(req)
            self.assertEqual(res.status_code, 200)
            self.assertEqual(user.website_link, 'https://instagram.com/moon_one1')

            bad_req = self.factory.post('/edit_profile/', {
                'user_id': 'moon_one1',
                'first_name': 'Moon',
                'website_link': 'javascript:alert(1)',
            })
            bad_req.session = _FakeSession({'user_id': 'moon_one1'})
            bad_res = edit_profile(bad_req)
            self.assertEqual(bad_res.status_code, 400)

    def test_profile_meet_me_renders_without_target_blank_popup(self):
        user = SimpleNamespace(
            pk=1,
            user_id='moon_one1',
            first_name='Moon',
            last_name='One',
            profile_picture=None,
            user_expectation='',
            location='',
            birthday=None,
            email='',
            phone='',
            other_info='',
            website_link='instagram.com/moon_one1',
            is_verified=False,
            is_private=False,
        )
        empty_filter = lambda *args, **kwargs: _EmptyQS()
        with patch('core.views.UserProfile.objects.get', return_value=user), \
             patch('core.views.UserProfile.objects.exclude', return_value=_EmptyQS()), \
             patch('core.views.UserPost.objects.filter', side_effect=empty_filter), \
             patch('core.views.Product.objects.filter', side_effect=empty_filter), \
             patch('core.views.QA_Session.objects.filter', side_effect=empty_filter), \
             patch('core.views.VoiceNote.objects.filter', side_effect=empty_filter), \
             patch('core.views.follower_following.objects.filter', side_effect=empty_filter), \
             patch('core.views.TrackRequest.objects.filter', side_effect=empty_filter), \
             patch('core.views.MemoryFolder.objects.filter', side_effect=empty_filter):
            req = self.factory.get('/tm_profile/')
            req.session = _FakeSession({'user_id': 'moon_one1'})
            res = profile_view(req)
            self.assertEqual(res.status_code, 200)
            self.assertIn(b'id="meet-platform-link"', res.content)
            self.assertIn(b'openExternalPlatformLink(event)', res.content)
            self.assertIn(b'MoonExternalLauncher', res.content)
            self.assertNotIn(b'target="_blank" class="panel-btn"', res.content)


class _FakeRadioObject(SimpleNamespace):
    def __init__(self, store, defaults=None, **kwargs):
        data = dict(defaults or {})
        data.update(kwargs)
        for fk_name in ('host', 'room', 'user', 'speaker'):
            fk_obj = data.get(fk_name)
            if fk_obj is not None and f'{fk_name}_id' not in data:
                data[f'{fk_name}_id'] = getattr(fk_obj, '_id', getattr(fk_obj, 'pk', getattr(fk_obj, 'id', None)))
        super().__init__(**data)
        self._store = store

    def save(self, *args, **kwargs):
        for fk_name in ('host', 'room', 'user', 'speaker', 'sender', 'receiver'):
            fk_obj = getattr(self, fk_name, None)
            if fk_obj is not None:
                setattr(self, f'{fk_name}_id', getattr(fk_obj, '_id', getattr(fk_obj, 'pk', getattr(fk_obj, 'id', None))))
        af = getattr(self, 'audio_file', None)
        if af is not None and not getattr(af, 'url', None):
            name = getattr(af, 'name', 'clip.m4a')
            try:
                af.url = f'/media/radio_segments/{name}'
            except Exception:
                pass
        if self not in self._store:
            self._store.append(self)
        return self

    def delete(self, *args, **kwargs):
        if self in self._store:
            self._store.remove(self)


class _MemRadioQS:
    def __init__(self, store, items=None):
        self._store = store
        self._items = list(store if items is None else items)

    @staticmethod
    def _norm_cmp(val):
        if isinstance(val, SimpleNamespace) or hasattr(val, '_id') or hasattr(val, 'pk'):
            oid = getattr(val, '_id', getattr(val, 'pk', getattr(val, 'id', None)))
            if oid is not None:
                return str(oid)
        return val

    @classmethod
    def _get_field_val(cls, obj, field_path):
        cur = obj
        for part in field_path.split('__'):
            if cur is None:
                return None
            if part in ('pk', 'id', '_id'):
                cur = getattr(cur, '_id', getattr(cur, 'pk', getattr(cur, 'id', None)))
            else:
                cur = getattr(cur, part, None)
        return cur

    @classmethod
    def _matches(cls, obj, kwargs, negate=False):
        for key, val in kwargs.items():
            matched = False
            if key.endswith('__gt'):
                matched = (cls._get_field_val(obj, key[:-4]) or 0) > val
            elif key.endswith('__gte'):
                matched = (cls._get_field_val(obj, key[:-5]) or 0) >= val
            elif key.endswith('__lt'):
                matched = (cls._get_field_val(obj, key[:-4]) or 0) < val
            elif key.endswith('__lte'):
                matched = (cls._get_field_val(obj, key[:-5]) or 0) <= val
            elif key.endswith('__in'):
                actual = cls._norm_cmp(cls._get_field_val(obj, key[:-4]))
                matched = actual in [cls._norm_cmp(x) for x in val]
            elif key.endswith('__iexact'):
                matched = str(cls._get_field_val(obj, key[:-8]) or '').lower() == str(val).lower()
            elif key.endswith('__icontains'):
                matched = str(val).lower() in str(cls._get_field_val(obj, key[:-11]) or '').lower()
            else:
                actual = cls._get_field_val(obj, key)
                if isinstance(actual, (cls, list, tuple, set)):
                    target_cmp = str(cls._norm_cmp(val))
                    matched = any(str(cls._norm_cmp(el)) == target_cmp for el in actual)
                elif key in ('pk', 'id', '_id') or key.endswith('_id') or hasattr(val, '_id') or hasattr(val, 'pk'):
                    matched = str(cls._norm_cmp(actual)) == str(cls._norm_cmp(val))
                else:
                    matched = actual == val
            if matched == negate:
                return False
        return True

    def select_related(self, *fields):
        return self

    def prefetch_related(self, *fields):
        return self

    @classmethod
    def _match_q(cls, obj, q_obj):
        if not isinstance(q_obj, Q):
            return True
        results = []
        for child in q_obj.children:
            if isinstance(child, Q):
                results.append(cls._match_q(obj, child))
            elif isinstance(child, tuple) and len(child) == 2:
                results.append(cls._matches(obj, {child[0]: child[1]}, negate=False))
        matched = any(results) if q_obj.connector == Q.OR else all(results)
        return (not matched) if q_obj.negated else matched

    def all(self):
        return self

    def filter(self, *args, **kwargs):
        matched_items = [
            o for o in self._items
            if all(self._match_q(o, arg) for arg in args) and self._matches(o, kwargs, negate=False)
        ]
        return _MemRadioQS(self._store, matched_items)

    def exclude(self, **kwargs):
        return _MemRadioQS(self._store, [o for o in self._items if self._matches(o, kwargs, negate=True)])

    def order_by(self, *fields):
        items = list(self._items)
        for field in reversed(fields):
            desc = field.startswith('-')
            attr = field[1:] if desc else field
            items.sort(key=lambda o: (getattr(o, attr, None) is None, getattr(o, attr, '') or ''), reverse=desc)
        return _MemRadioQS(self._store, items)

    def distinct(self):
        seen = []
        unique = []
        for obj in self._items:
            marker = getattr(obj, 'pk', None) or getattr(obj, 'id', None) or id(obj)
            if marker not in seen:
                seen.append(marker)
                unique.append(obj)
        return _MemRadioQS(self._store, unique)

    def values_list(self, *fields, flat=False):
        if flat and len(fields) == 1:
            return [getattr(o, fields[0], None) for o in self._items]
        return [tuple(getattr(o, f, None) for f in fields) for o in self._items]

    def first(self):
        return self._items[0] if self._items else None

    def get(self, **kwargs):
        found = self.filter(**kwargs).first()
        if found is None:
            raise Http404('Not found')
        return found

    def last(self):
        return self._items[-1] if self._items else None

    def count(self):
        return len(self._items)

    def exists(self):
        return bool(self._items)

    def delete(self):
        deleted = len(self._items)
        for obj in self._items:
            if obj in self._store:
                self._store.remove(obj)
        return deleted, {}

    def update(self, **kwargs):
        for obj in self._items:
            for k, v in kwargs.items():
                setattr(obj, k, v)
        return len(self._items)

    def __iter__(self):
        return iter(self._items)

    def __len__(self):
        return len(self._items)

    def __getitem__(self, item):
        res = self._items[item]
        if isinstance(item, slice):
            return _MemRadioQS(self._store, res)
        return res


class _MemRadioManager:
    def __init__(self, store, defaults_fn, model_cls=None):
        self._store = store
        self._defaults_fn = defaults_fn
        self._model_cls = model_cls
        self._seq = 1

    def _next_oid(self):
        from bson import ObjectId
        oid = ObjectId(f'507f1f77bcf86cd79943{self._seq:04x}')
        self._seq += 1
        return oid

    def all(self):
        return _MemRadioQS(self._store)

    def count(self):
        return self.all().count()

    def select_related(self, *fields):
        return self.all().select_related(*fields)

    def prefetch_related(self, *fields):
        return self.all().prefetch_related(*fields)

    def filter(self, *args, **kwargs):
        return self.all().filter(*args, **kwargs)

    def exclude(self, **kwargs):
        return self.all().exclude(**kwargs)

    def order_by(self, *fields):
        return self.all().order_by(*fields)

    def get(self, **kwargs):
        found = self.filter(**kwargs).first()
        if found is None:
            exc = getattr(self._model_cls, 'DoesNotExist', Exception)
            raise exc('Not found')
        return found

    def create(self, **kwargs):
        oid = self._next_oid()
        defaults = dict(self._defaults_fn(oid))
        for k, v in kwargs.items():
            if not k.endswith('_id') and f'{k}_id' not in defaults and f'{k}_id' not in kwargs:
                if hasattr(v, 'pk'):
                    defaults[f'{k}_id'] = v.pk
                elif hasattr(v, 'id'):
                    defaults[f'{k}_id'] = v.id
        obj = _FakeRadioObject(self._store, defaults=defaults, **kwargs)
        obj.save()
        return obj

    def get_or_create(self, defaults=None, **kwargs):
        existing = self.filter(**kwargs).first()
        if existing is not None:
            return existing, False
        merged = dict(kwargs)
        if defaults:
            merged.update(defaults)
        return self.create(**merged), True


class LiveRadioTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.host_user = SimpleNamespace(
            pk=1,
            user_id='host_moon',
            first_name='Host',
            last_name='Moon',
            profile_picture=None,
            is_private=False,
            who_can_radio='all_over',
            blocked_users=_MemRadioQS([]),
        )
        self.guest_user = SimpleNamespace(
            pk=2,
            user_id='guest_star',
            first_name='Guest',
            last_name='Star',
            profile_picture=None,
            is_private=False,
            who_can_radio='all_over',
            blocked_users=_MemRadioQS([]),
        )
        self.users_store = [self.host_user, self.guest_user]
        self.rooms_store = []
        self.participants_store = []
        self.segments_store = []

        for u in self.users_store:
            u.save = Mock()

        self.users_mgr = _MemRadioManager(
            self.users_store,
            lambda oid: {'pk': str(oid)},
            UserProfile,
        )
        self.rooms_mgr = _MemRadioManager(
            self.rooms_store,
            lambda oid: {
                '_id': oid,
                'id': oid,
                'pk': oid,
                'title': 'Live Radio',
                'description': '',
                'host_user_id': 'host_moon',
                'status': LiveRadioRoom.STATUS_LIVE,
                'blocked_user_ids': [],
                'created_at': timezone.now(),
                'ended_at': None,
                'posted_at': None,
            },
            LiveRadioRoom,
        )
        self.parts_mgr = _MemRadioManager(
            self.participants_store,
            lambda oid: {
                '_id': oid,
                'id': oid,
                'pk': oid,
                'room_id': '',
                'user_id': '',
                'state': LiveRadioParticipant.STATE_JOINED,
                'is_host': False,
                'joined_at': timezone.now(),
                'last_seen_at': timezone.now(),
            },
            LiveRadioParticipant,
        )
        self.segs_mgr = _MemRadioManager(
            self.segments_store,
            lambda oid: {
                '_id': oid,
                'id': oid,
                'pk': oid,
                'room_id': '',
                'seq': len(self.segments_store) + 1,
                'speaker_id': '',
                'segment_type': LiveRadioSegment.TYPE_SYSTEM,
                'audio_file': None,
                'message_text': '',
                'duration_seconds': 0.0,
                'created_at': timezone.now(),
            },
            LiveRadioSegment,
        )

    @staticmethod
    def _fake_get_object_or_404(klass, *args, **kwargs):
        if isinstance(klass, (_MemRadioManager, _MemRadioQS)):
            return klass.get(*args, **kwargs)
        from django.shortcuts import get_object_or_404
        return get_object_or_404(klass, *args, **kwargs)

    def _patches(self):
        return (
            patch('core.views.UserProfile.objects', self.users_mgr),
            patch('core.views.LiveRadioRoom.objects', self.rooms_mgr),
            patch('core.views.LiveRadioParticipant.objects', self.parts_mgr),
            patch('core.views.LiveRadioSegment.objects', self.segs_mgr),
            patch('core.views.BlockList.objects', _MemRadioManager([], lambda oid: {})),
            patch('core.views.get_object_or_404', side_effect=self._fake_get_object_or_404),
            patch('core.views._can_access_owner_setting', return_value=True),
        )

    def test_unauthenticated_radio_and_start_radio_redirect(self):
        req1 = self.factory.get('/radio/')
        req1.session = _FakeSession({})
        res1 = radio_view(req1)
        self.assertEqual(res1.status_code, 302)

        req2 = self.factory.get('/start_radio/')
        req2.session = _FakeSession({})
        res2 = start_radio_view(req2)
        self.assertEqual(res2.status_code, 302)

    def test_authenticated_radio_and_start_radio_pages_render(self):
        p1, p2, p3, p4, p5, p6, p7 = self._patches()
        with p1, p2, p3, p4, p5, p6, p7:
            req1 = self.factory.get('/radio/')
            req1.session = _FakeSession({'user_id': 'host_moon'})
            res1 = radio_view(req1)
            self.assertEqual(res1.status_code, 200)
            self.assertIn(b'Start Live Radio', res1.content)
            self.assertIn(b'MoonVoiceRecorder', res1.content)

            req2 = self.factory.get('/start_radio/')
            req2.session = _FakeSession({'user_id': 'host_moon'})
            res2 = start_radio_view(req2)
            self.assertEqual(res2.status_code, 200)
            self.assertIn(b'Start Radio Shows', res2.content)

    def test_full_live_radio_join_speak_block_finish_and_post_flow(self):
        p1, p2, p3, p4, p5, p6, p7 = self._patches()
        with p1, p2, p3, p4, p5, p6, p7:
            # 1. Host starts Live Radio
            start_req = self.factory.post(
                '/radio/start/',
                data=json.dumps({'title': 'Midnight Moon Talk', 'description': 'Open voice room'}),
                content_type='application/json',
            )
            start_req.session = _FakeSession({'user_id': 'host_moon'})
            start_res = start_live_radio_api(start_req)
            self.assertEqual(start_res.status_code, 200)
            start_data = json.loads(start_res.content)
            self.assertEqual(start_data['status'], 'success')
            room_id = start_data['room']['id']

            # Lobby lists the active room
            lobby_req = self.factory.get('/radio/lobby/')
            lobby_req.session = _FakeSession({'user_id': 'guest_star'})
            lobby_data = json.loads(live_radio_lobby_api(lobby_req).content)
            self.assertEqual(len(lobby_data['live_rooms']), 1)

            # 2. Guest joins Live Radio
            join_req = self.factory.post(f'/radio/join/{room_id}/')
            join_req.session = _FakeSession({'user_id': 'guest_star'})
            join_res = join_live_radio_api(join_req, room_id)
            self.assertEqual(join_res.status_code, 200)

            # 3. Guest speaks with audio clip and sends public text message
            clip = SimpleUploadedFile('voice.m4a', b'fake-m4a-audio', content_type='audio/mp4')
            speak_audio_req = self.factory.post(
                f'/radio/speak/{room_id}/',
                data={'audio': clip, 'duration': '3.5'},
            )
            speak_audio_req.session = _FakeSession({'user_id': 'guest_star'})
            speak_audio_res = speak_live_radio_api(speak_audio_req, room_id)
            self.assertEqual(speak_audio_res.status_code, 200)
            self.assertEqual(json.loads(speak_audio_res.content)['segment']['segment_type'], 'audio')

            speak_text_req = self.factory.post(
                f'/radio/speak/{room_id}/',
                data=json.dumps({'message_text': 'Hello Moon Radio!'}),
                content_type='application/json',
            )
            speak_text_req.session = _FakeSession({'user_id': 'guest_star'})
            speak_text_res = speak_live_radio_api(speak_text_req, room_id)
            self.assertEqual(speak_text_res.status_code, 200)
            self.assertEqual(json.loads(speak_text_res.content)['segment']['segment_type'], 'text')

            # 4. Non-host cannot block users (403)
            guest_block_req = self.factory.post(
                f'/radio/block/{room_id}/',
                data=json.dumps({'target_user_id': 'host_moon', 'action': 'block'}),
                content_type='application/json',
            )
            guest_block_req.session = _FakeSession({'user_id': 'guest_star'})
            self.assertEqual(block_live_radio_user_api(guest_block_req, room_id).status_code, 403)

            # 5. Host blocks & kicks guest -> guest gets 403 on state, join, and speak
            host_block_req = self.factory.post(
                f'/radio/block/{room_id}/',
                data=json.dumps({'target_user_id': 'guest_star', 'action': 'block'}),
                content_type='application/json',
            )
            host_block_req.session = _FakeSession({'user_id': 'host_moon'})
            self.assertEqual(block_live_radio_user_api(host_block_req, room_id).status_code, 200)

            blocked_state_req = self.factory.get(f'/radio/state/{room_id}/')
            blocked_state_req.session = _FakeSession({'user_id': 'guest_star'})
            self.assertEqual(live_radio_state_api(blocked_state_req, room_id).status_code, 403)

            blocked_join_req = self.factory.post(f'/radio/join/{room_id}/')
            blocked_join_req.session = _FakeSession({'user_id': 'guest_star'})
            self.assertEqual(join_live_radio_api(blocked_join_req, room_id).status_code, 403)

            blocked_speak_req = self.factory.post(
                f'/radio/speak/{room_id}/',
                data=json.dumps({'message_text': 'Still here?'}),
                content_type='application/json',
            )
            blocked_speak_req.session = _FakeSession({'user_id': 'guest_star'})
            self.assertEqual(speak_live_radio_api(blocked_speak_req, room_id).status_code, 403)

            # Host can unblock guest
            host_unblock_req = self.factory.post(
                f'/radio/block/{room_id}/',
                data=json.dumps({'target_user_id': 'guest_star', 'action': 'unblock'}),
                content_type='application/json',
            )
            host_unblock_req.session = _FakeSession({'user_id': 'host_moon'})
            unblock_res = block_live_radio_user_api(host_unblock_req, room_id)
            self.assertEqual(unblock_res.status_code, 200)
            self.assertEqual(json.loads(unblock_res.content)['blocked_user_ids'], [])

            # 6. Non-host cannot finish or post
            guest_fin_req = self.factory.post(f'/radio/finish/{room_id}/')
            guest_fin_req.session = _FakeSession({'user_id': 'guest_star'})
            self.assertEqual(finish_live_radio_api(guest_fin_req, room_id).status_code, 403)

            guest_post_req = self.factory.post(
                f'/radio/post/{room_id}/',
                data=json.dumps({'title': 'Hack'}),
                content_type='application/json',
            )
            guest_post_req.session = _FakeSession({'user_id': 'guest_star'})
            self.assertEqual(post_live_radio_api(guest_post_req, room_id).status_code, 403)

            # 7. Host finishes -> posts to /start_radio/
            host_fin_req = self.factory.post(f'/radio/finish/{room_id}/')
            host_fin_req.session = _FakeSession({'user_id': 'host_moon'})
            fin_res = finish_live_radio_api(host_fin_req, room_id)
            self.assertEqual(fin_res.status_code, 200)
            self.assertEqual(json.loads(fin_res.content)['room']['status'], LiveRadioRoom.STATUS_ENDED)

            host_post_req = self.factory.post(
                f'/radio/post/{room_id}/',
                data=json.dumps({'title': 'Midnight Show Ep 1', 'description': 'Great session'}),
                content_type='application/json',
            )
            host_post_req.session = _FakeSession({'user_id': 'host_moon'})
            post_res = post_live_radio_api(host_post_req, room_id)
            self.assertEqual(post_res.status_code, 200)
            post_data = json.loads(post_res.content)
            self.assertEqual(post_data['url'], '/start_radio/')

            # Verify Start Radio page renders the posted show
            sr_req = self.factory.get('/start_radio/')
            sr_req.session = _FakeSession({'user_id': 'guest_star'})
            sr_res = start_radio_view(sr_req)
            self.assertEqual(sr_res.status_code, 200)
            self.assertIn(b'Midnight Show Ep 1', sr_res.content)
            self.assertIn(b'Hello Moon Radio!', sr_res.content)

            # 8. Host deletes posted show (non-host gets 403)
            guest_del_req = self.factory.post(f'/radio/delete/{room_id}/')
            guest_del_req.session = _FakeSession({'user_id': 'guest_star'})
            self.assertEqual(delete_posted_radio_api(guest_del_req, room_id).status_code, 403)

            host_del_req = self.factory.post(f'/radio/delete/{room_id}/')
            host_del_req.session = _FakeSession({'user_id': 'host_moon'})
            self.assertEqual(delete_posted_radio_api(host_del_req, room_id).status_code, 200)
            self.assertEqual(len(self.rooms_store), 0)


class JoinRadioSessionTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.public_host = SimpleNamespace(
            pk=10,
            user_id='public_speaker',
            first_name='Public',
            last_name='Speaker',
            profile_picture=None,
            is_private=False,
            who_can_radio='trackers',
            blocked_users=_MemRadioQS([]),
            save=Mock(),
        )
        self.private_host = SimpleNamespace(
            pk=11,
            user_id='private_user',
            first_name='Private',
            last_name='User',
            profile_picture=None,
            is_private=True,
            who_can_radio='all_over',
            blocked_users=_MemRadioQS([]),
            save=Mock(),
        )
        self.stranger_viewer = SimpleNamespace(
            pk=12,
            user_id='stranger_moon',
            first_name='Stranger',
            last_name='Moon',
            profile_picture=None,
            is_private=False,
            who_can_radio='all_over',
            blocked_users=_MemRadioQS([]),
            save=Mock(),
        )
        self.users_store = [self.public_host, self.private_host, self.stranger_viewer]
        self.recs_store = []
        self.rooms_store = []
        self.parts_store = []
        self.segs_store = []
        self.voice_notes_store = []

        self.users_mgr = _MemRadioManager(self.users_store, lambda oid: {'pk': str(oid)}, UserProfile)
        self.recs_mgr = _MemRadioManager(
            self.recs_store,
            lambda oid: {
                '_id': oid,
                'id': oid,
                'pk': oid,
                'user': self.public_host,
                'room': None,
                'title': 'Public Voice',
                'status': ActiveVoiceRecording.STATUS_RECORDING,
                'started_at': timezone.now(),
                'last_ping_at': timezone.now(),
            },
            ActiveVoiceRecording,
        )
        self.rooms_mgr = _MemRadioManager(
            self.rooms_store,
            lambda oid: {
                '_id': oid,
                'id': oid,
                'pk': oid,
                'title': 'Live Radio',
                'description': '',
                'host': self.public_host,
                'status': LiveRadioRoom.STATUS_LIVE,
                'blocked_user_ids': [],
                'created_at': timezone.now(),
                'ended_at': None,
                'posted_at': None,
            },
            LiveRadioRoom,
        )
        self.parts_mgr = _MemRadioManager(
            self.parts_store,
            lambda oid: {
                '_id': oid,
                'id': oid,
                'pk': oid,
                'room': None,
                'user': None,
                'state': LiveRadioParticipant.STATE_JOINED,
                'joined_at': timezone.now(),
                'last_seen_at': timezone.now(),
            },
            LiveRadioParticipant,
        )
        self.segs_mgr = _MemRadioManager(
            self.segs_store,
            lambda oid: {
                '_id': oid,
                'id': oid,
                'pk': oid,
                'room': None,
                'seq': len(self.segs_store) + 1,
                'speaker': None,
                'segment_type': LiveRadioSegment.TYPE_SYSTEM,
                'audio_file': None,
                'message_text': '',
                'duration_seconds': 0.0,
                'created_at': timezone.now(),
            },
            LiveRadioSegment,
        )
        self.voice_notes_mgr = _MemRadioManager(
            self.voice_notes_store,
            lambda oid: {
                '_id': oid,
                'id': oid,
                'pk': oid,
                'user': self.public_host,
                'audio_file': None,
                'created_at': timezone.now(),
            },
            VoiceNote,
        )

    def _patches(self):
        return (
            patch('core.views.UserProfile.objects', self.users_mgr),
            patch('core.views.ActiveVoiceRecording.objects', self.recs_mgr),
            patch('core.views.LiveRadioRoom.objects', self.rooms_mgr),
            patch('core.views.LiveRadioParticipant.objects', self.parts_mgr),
            patch('core.views.LiveRadioSegment.objects', self.segs_mgr),
            patch('core.views.VoiceNote.objects', self.voice_notes_mgr),
            patch('core.views.BlockList.objects', _MemRadioManager([], lambda oid: {})),
            patch('core.views.follower_following.objects', _MemRadioManager([], lambda oid: {})),
            patch('core.views.get_object_or_404', side_effect=LiveRadioTests._fake_get_object_or_404),
        )

    def test_unauthenticated_join_radio_session_redirects_and_api_returns_401(self):
        req = self.factory.get('/join_radio_session/')
        req.session = _FakeSession({})
        self.assertEqual(join_radio_session(req).status_code, 302)

        feed_req = self.factory.get('/join_radio_session/feed/')
        feed_req.session = _FakeSession({})
        self.assertEqual(join_radio_session_feed_api(feed_req).status_code, 401)

    def test_public_active_voice_and_live_radio_visible_and_joinable_without_tracking(self):
        p1, p2, p3, p4, p5, p6, p7, p8, p9 = self._patches()
        with p1, p2, p3, p4, p5, p6, p7, p8, p9:
            # 1. Private user & public host both start active voice recordings
            priv_rec_req = self.factory.post(
                '/voice_recording_status/',
                data=json.dumps({'action': 'start', 'title': 'Secret Recording'}),
                content_type='application/json',
            )
            priv_rec_req.session = _FakeSession({'user_id': 'private_user'})
            priv_res = voice_recording_status_api(priv_rec_req)
            self.assertEqual(priv_res.status_code, 200)
            priv_rec_id = json.loads(priv_res.content)['recording_id']

            pub_rec_req = self.factory.post(
                '/voice_recording_status/',
                data=json.dumps({'action': 'start', 'title': 'Open Public Jam'}),
                content_type='application/json',
            )
            pub_rec_req.session = _FakeSession({'user_id': 'public_speaker'})
            pub_res = voice_recording_status_api(pub_rec_req)
            self.assertEqual(pub_res.status_code, 200)
            pub_rec_id = json.loads(pub_res.content)['recording_id']

            # Private & public users both start live radios
            priv_radio_req = self.factory.post(
                '/radio/start/',
                data=json.dumps({'title': 'Private Radio Show'}),
                content_type='application/json',
            )
            priv_radio_req.session = _FakeSession({'user_id': 'private_user'})
            self.assertEqual(start_live_radio_api(priv_radio_req).status_code, 200)

            pub_radio_req = self.factory.post(
                '/radio/start/',
                data=json.dumps({'title': 'Public Late Night FM'}),
                content_type='application/json',
            )
            pub_radio_req.session = _FakeSession({'user_id': 'public_speaker'})
            pub_radio_res = start_live_radio_api(pub_radio_req)
            self.assertEqual(pub_radio_res.status_code, 200)
            pub_room_id = json.loads(pub_radio_res.content)['room']['id']

            # 2. Stranger (not tracking anyone!) opens /join_radio_session/ and /join_radio_session/feed/
            page_req = self.factory.get('/join_radio_session/')
            page_req.session = _FakeSession({'user_id': 'stranger_moon'})
            page_res = join_radio_session(page_req)
            self.assertEqual(page_res.status_code, 200)
            self.assertIn(b'Open Public Jam', page_res.content)
            self.assertIn(b'Public Late Night FM', page_res.content)
            self.assertNotIn(b'Secret Recording', page_res.content)
            self.assertNotIn(b'Private Radio Show', page_res.content)

            feed_req = self.factory.get('/join_radio_session/feed/')
            feed_req.session = _FakeSession({'user_id': 'stranger_moon'})
            feed_data = json.loads(join_radio_session_feed_api(feed_req).content)
            self.assertEqual(len(feed_data['voice_recordings']), 1)
            self.assertEqual(feed_data['voice_recordings'][0]['user_id'], 'public_speaker')
            self.assertEqual(len(feed_data['live_rooms']), 1)
            self.assertEqual(feed_data['live_rooms'][0]['host_id'], 'public_speaker')

            # 3. Private recording stays blocked (403); stranger CAN join public recording without tracking
            priv_join_req = self.factory.post(f'/join_voice_recording/{priv_rec_id}/')
            priv_join_req.session = _FakeSession({'user_id': 'stranger_moon'})
            self.assertEqual(join_voice_recording_api(priv_join_req, priv_rec_id).status_code, 403)

            pub_join_req = self.factory.post(f'/join_voice_recording/{pub_rec_id}/')
            pub_join_req.session = _FakeSession({'user_id': 'stranger_moon'})
            pub_join_res = join_voice_recording_api(pub_join_req, pub_rec_id)
            self.assertEqual(pub_join_res.status_code, 200)
            pub_join_data = json.loads(pub_join_res.content)
            self.assertTrue(pub_join_data['redirect_url'].startswith('/radio/?room='))

            # Heartbeat sees stranger joined!
            hb_req = self.factory.post(
                '/voice_recording_status/',
                data=json.dumps({'action': 'heartbeat', 'recording_id': pub_rec_id}),
                content_type='application/json',
            )
            hb_req.session = _FakeSession({'user_id': 'public_speaker'})
            hb_data = json.loads(voice_recording_status_api(hb_req).content)
            self.assertEqual(hb_data['joined_room_id'], pub_join_data['room_id'])
            self.assertEqual(hb_data['latest_joiner'], 'stranger_moon')

            # Saving the voice note shares audio into the joined live session too
            clip = SimpleUploadedFile('session.m4a', b'voice-bytes', content_type='audio/mp4')
            save_req = self.factory.post(
                '/save_voice_note/',
                data={'audio': clip, 'recording_id': pub_rec_id, 'duration': '4'},
            )
            save_req.session = _FakeSession({'user_id': 'public_speaker'})
            save_res = save_voice_note(save_req)
            self.assertEqual(save_res.status_code, 200)
            self.assertEqual(json.loads(save_res.content)['room_id'], pub_join_data['room_id'])

            # 4. Stranger can also join the public Live Radio directly as participant even without tracking
            join_live_req = self.factory.post(f'/radio/join/{pub_room_id}/')
            join_live_req.session = _FakeSession({'user_id': 'stranger_moon'})
            self.assertEqual(join_live_radio_api(join_live_req, pub_room_id).status_code, 200)

            # Stopping recording clears active session list
            stop_req = self.factory.post(
                '/voice_recording_status/',
                data=json.dumps({'action': 'stop', 'recording_id': pub_rec_id}),
                content_type='application/json',
            )
            stop_req.session = _FakeSession({'user_id': 'public_speaker'})
            self.assertEqual(voice_recording_status_api(stop_req).status_code, 200)


class WatchHeaderTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_unauthenticated_watch_view_redirects(self):
        req = self.factory.get('/watch_show/')
        req.session = _FakeSession({})
        res = watch_view(req)
        self.assertEqual(res.status_code, 302)

    def test_watch_view_renders_animated_header_and_reel_controls(self):
        viewer = SimpleNamespace(
            pk=1,
            user_id='moon_viewer',
            profile_picture=None,
            is_private=False,
        )
        video_post = SimpleNamespace(
            id='507f1f77bcf86cd799439099',
            author=viewer,
            post_image=SimpleNamespace(url='/media/posts/sample.mp4'),
            post_caption='Orbit Reel',
            likes=_MemRadioManager([], lambda oid: {}),
            comments=_MemRadioManager([], lambda oid: {}),
            shares=_MemRadioManager([], lambda oid: {}),
            media_type='video',
            created_at=timezone.now(),
        )
        users_mgr = _MemRadioManager([viewer], lambda oid: {'pk': str(oid)}, UserProfile)
        posts_mgr = _MemRadioManager([video_post], lambda oid: {}, UserPost)
        ff_mgr = _MemRadioManager([], lambda oid: {}, follower_following)

        groups_mgr = _MemRadioManager([], lambda oid: {}, Group)

        with patch('core.views.UserProfile.objects', users_mgr), \
             patch('core.views.UserPost.objects', posts_mgr), \
             patch('core.views.follower_following.objects', ff_mgr), \
             patch('core.views.Group.objects', groups_mgr), \
             patch('core.views._can_access_owner_setting', return_value=True):
            req = self.factory.get('/watch_show/')
            req.session = _FakeSession({'user_id': 'moon_viewer'})
            res = watch_view(req)

            self.assertEqual(res.status_code, 200)
            self.assertIn(b'class="watch-header"', res.content)
            self.assertIn(b'class="watch-brand-pill"', res.content)
            self.assertIn(b'class="moon-orbit-ring"', res.content)
            self.assertIn(b'id="watchSoundBtn"', res.content)
            self.assertIn(b'id="watchReelCounter"', res.content)
            self.assertIn(b'>1 / 1<', res.content)
            self.assertIn(b'/make_reel/', res.content)
            self.assertIn(b'data-can-like="true"', res.content)

    def test_watch_view_renders_like_comment_animations_and_shares_reel_with_note_to_gp(self):
        from .views import share_post_direct

        viewer = SimpleNamespace(
            pk=1,
            user_id='moon_viewer',
            profile_picture=None,
            is_private=False,
            who_can_read='all_over',
            who_can_share='all_over',
            blocked_users=_MemRadioQS([]),
        )
        video_post = SimpleNamespace(
            id='507f1f77bcf86cd799439099',
            pk='507f1f77bcf86cd799439099',
            author=viewer,
            post_image=SimpleNamespace(url='/media/posts/sample.mp4'),
            post_caption='Orbit Reel',
            likes=_MemRadioManager([], lambda oid: {}),
            comments=_MemRadioManager([], lambda oid: {}),
            shares=_MemRadioManager([], lambda oid: {}),
            media_type='video',
            created_at=timezone.now(),
        )
        group_id = '507f1f77bcf86cd799439044'
        group_obj = SimpleNamespace(
            id=group_id,
            pk=group_id,
            name='Reels Crew GP',
            dp=None,
            created_by=viewer,
            created_at=timezone.now(),
            members=_MemRadioQS([viewer], [viewer]),
        )
        users_mgr = _MemRadioManager([viewer], lambda oid: {'pk': str(oid)}, UserProfile)
        posts_mgr = _MemRadioManager([video_post], lambda oid: {}, UserPost)
        groups_mgr = _MemRadioManager([group_obj], lambda oid: {'pk': str(oid)}, Group)
        group_msgs_store = []
        group_msgs_mgr = _MemRadioManager(
            group_msgs_store,
            lambda oid: {'id': str(oid), 'timestamp': timezone.now(), 'is_system': False},
            GroupMessage,
        )
        empty_mgr = _MemRadioManager([], lambda oid: {})

        with patch('core.views.UserProfile.objects', users_mgr), \
             patch('core.views.UserPost.objects', posts_mgr), \
             patch('core.views.Group.objects', groups_mgr), \
             patch('core.views.GroupMessage.objects', group_msgs_mgr), \
             patch('core.views.PostShare.objects', empty_mgr), \
             patch('core.views.follower_following.objects', empty_mgr), \
             patch('core.views.Message.objects', empty_mgr), \
             patch('core.views.ActiveVoiceRecording.objects', empty_mgr), \
             patch('core.views._can_access_owner_setting', return_value=True):
            req = self.factory.get('/watch_show/')
            req.session = _FakeSession({'user_id': 'moon_viewer'})
            res = watch_view(req)
            self.assertEqual(res.status_code, 200)
            self.assertContains(res, 'triggerWatchLikeCelebration')
            self.assertContains(res, 'watchBigHeartPop')
            self.assertContains(res, 'watchCommentSlideIn')
            self.assertContains(res, 'triggerCommentSparkleBurst')
            self.assertContains(res, 'Groups (GP)')
            self.assertContains(res, 'Reels Crew GP')
            self.assertContains(res, 'sendWatchShareToGroup')
            self.assertContains(res, 'watchShareNoteInput')

            share_req = self.factory.post(
                '/share_post/',
                data=json.dumps({
                    'post_id': '507f1f77bcf86cd799439099',
                    'group_id': group_id,
                    'note': 'Check out this watch reel!',
                }),
                content_type='application/json',
            )
            share_req.session = _FakeSession({'user_id': 'moon_viewer'})
            share_res = share_post_direct(share_req)
            self.assertEqual(share_res.status_code, 200)
            self.assertEqual(json.loads(share_res.content)['chat_url'], f'/group_chat/{group_id}/')
            self.assertEqual(len(group_msgs_store), 2)
            self.assertEqual(group_msgs_store[0].body, 'moon-post:507f1f77bcf86cd799439099')
            self.assertEqual(group_msgs_store[1].body, 'Check out this watch reel!')


class MoonDialogMiddlewareTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_middleware_injects_animated_dialog_script_into_html_only(self):
        from django.http import HttpResponse, JsonResponse
        from django.contrib.staticfiles import finders
        from .middleware import MoonDialogMiddleware

        self.assertIsNotNone(finders.find('js/moon_dialogs.js'))

        html_mw = MoonDialogMiddleware(lambda r: HttpResponse('<html><head><title>Test</title></head><body>Hi</body></html>', content_type='text/html'))
        html_res = html_mw(self.factory.get('/'))
        self.assertEqual(html_res.status_code, 200)
        self.assertIn(b'js/moon_dialogs.js', html_res.content)
        self.assertEqual(html_res.content.count(b'moon_dialogs.js'), 1)

        # Calling again on already-injected HTML does not duplicate the script
        res_twice = MoonDialogMiddleware(lambda r: html_res)(self.factory.get('/'))
        self.assertEqual(res_twice.content.count(b'moon_dialogs.js'), 1)

        json_mw = MoonDialogMiddleware(lambda r: JsonResponse({'status': 'ok'}))
        json_res = json_mw(self.factory.get('/api/'))
        self.assertNotIn(b'moon_dialogs.js', json_res.content)

    def test_moon_dialogs_script_defines_animated_english_overrides(self):
        import pathlib
        js_path = pathlib.Path(settings.BASE_DIR) / 'static' / 'js' / 'moon_dialogs.js'
        content = js_path.read_text(encoding='utf-8')
        self.assertIn('moonDlgPopIn', content)
        self.assertIn('moonDlgSpin', content)
        self.assertIn('window.alert =', content)
        self.assertIn('window.moonConfirm =', content)
        self.assertIn('window.moonPrompt =', content)
        self.assertIn("'Confirm Action'", content)
        self.assertIn("'Cancel'", content)


class ReelMakerCameraTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_make_reel_view_supports_front_and_back_camera_switching(self):
        req = self.factory.get('/make_reel/')
        res = make_reel_view(req)
        self.assertEqual(res.status_code, 200)
        self.assertIn(b'id="switchCameraBtn"', res.content)
        self.assertIn(b'onclick="switchCamera()"', res.content)
        self.assertIn(b"'environment'", res.content)
        self.assertIn(b'id="retakeBtn"', res.content)


class HealthzTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_healthz_returns_ok_json(self):
        res = healthz_view(self.factory.get('/healthz/'))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(json.loads(res.content), {'status': 'ok'})


class PrivateOrbitTrackRequestTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.public_user = SimpleNamespace(
            pk=1,
            user_id='orbit_public',
            first_name='Public',
            last_name='User',
            profile_picture=None,
            is_private=False,
            is_verified=False,
            who_can_read='all_over',
            who_can_message='all_over',
            who_can_radio='all_over',
            who_can_like='all_over',
            who_can_see_like='all_over',
            who_can_comment='all_over',
            who_can_share='all_over',
            who_can_story='all_over',
            blocked_users=_MemRadioManager([], lambda oid: {}),
        )
        self.private_a = SimpleNamespace(
            pk=2,
            user_id='private_alpha',
            first_name='Alpha',
            last_name='Moon',
            profile_picture=None,
            is_private=True,
            is_verified=False,
            who_can_read='all_over',
            who_can_message='all_over',
            who_can_radio='all_over',
            who_can_like='all_over',
            who_can_see_like='all_over',
            who_can_comment='all_over',
            who_can_share='all_over',
            who_can_story='all_over',
            blocked_users=_MemRadioManager([], lambda oid: {}),
        )
        self.private_b = SimpleNamespace(
            pk=3,
            user_id='private_beta',
            first_name='Beta',
            last_name='Moon',
            profile_picture=None,
            is_private=True,
            is_verified=False,
            who_can_read='all_over',
            who_can_message='all_over',
            who_can_radio='all_over',
            who_can_like='all_over',
            who_can_see_like='all_over',
            who_can_comment='all_over',
            who_can_share='all_over',
            who_can_story='all_over',
            blocked_users=_MemRadioManager([], lambda oid: {}),
        )
        self.users = [self.public_user, self.private_a, self.private_b]
        self.follows = []
        self.requests = []
        self.notifications = []
        self.blocks = []
        self.posts = [
            SimpleNamespace(
                id='post-beta',
                pk='post-beta',
                author=self.private_b,
                post_caption='Secret Beta Post',
                post_image=SimpleNamespace(url='/media/beta.jpg'),
                media_type='image',
                created_at=timezone.now(),
            ),
            SimpleNamespace(
                id='post-alpha',
                pk='post-alpha',
                author=self.private_a,
                post_caption='Secret Alpha Post',
                post_image=SimpleNamespace(url='/media/alpha.jpg'),
                media_type='image',
                created_at=timezone.now(),
            ),
        ]

    def _patch_env(self):
        from contextlib import ExitStack
        now = timezone.now()
        stack = ExitStack()
        stack.enter_context(patch('core.views.get_object_or_404', side_effect=lambda cls, **kw: cls.objects.get(**kw)))
        stack.enter_context(patch('core.views.UserProfile.objects', _MemRadioManager(self.users, lambda oid: {'pk': str(oid)}, UserProfile)))
        stack.enter_context(patch('core.views.follower_following.objects', _MemRadioManager(self.follows, lambda oid: {'is_close_friends': False}, follower_following)))
        stack.enter_context(patch('core.views.TrackRequest.objects', _MemRadioManager(self.requests, lambda oid: {'status': 'pending', 'created_at': now}, TrackRequest)))
        stack.enter_context(patch('core.views.Notification.objects', _MemRadioManager(self.notifications, lambda oid: {'id': str(oid), 'is_read': False, 'created_at': now}, Notification)))
        stack.enter_context(patch('core.views.BlockList.objects', _MemRadioManager(self.blocks, lambda oid: {}, BlockList)))
        stack.enter_context(patch('core.views.UserPost.objects', _MemRadioManager(self.posts, lambda oid: {}, UserPost)))
        stack.enter_context(patch('core.views.Product.objects', _MemRadioManager([], lambda oid: {}, Product)))
        stack.enter_context(patch('core.views.QA_Session.objects', _MemRadioManager([], lambda oid: {}, QA_Session)))
        stack.enter_context(patch('core.views.VoiceNote.objects', _MemRadioManager([], lambda oid: {}, VoiceNote)))
        stack.enter_context(patch('core.views.MemoryFolder.objects', _MemRadioManager([], lambda oid: {}, MemoryFolder)))
        stack.enter_context(patch('core.views.StoryMemory.objects', _MemRadioManager([], lambda oid: {}, StoryMemory)))
        stack.enter_context(patch('core.views.Message.objects', _MemRadioManager([], lambda oid: {}, Message)))
        stack.enter_context(patch('core.views.Group.objects', _MemRadioManager([], lambda oid: {}, Group)))
        return stack

    def test_private_orbit_request_waiting_confirm_retrack_and_dual_private(self):
        with self._patch_env():
            # 1. Public user requests private_beta -> pending/waiting, NOT in followers yet
            req = self.factory.post(
                '/toggle_follow/',
                data=json.dumps({'target_user_id': 'private_beta'}),
                content_type='application/json',
            )
            req.session = _FakeSession({'user_id': 'orbit_public'})
            res = toggle_follow_view(req)
            self.assertEqual(res.status_code, 200)
            data = json.loads(res.content)
            self.assertEqual(data['action'], 'requested')
            self.assertEqual(len(self.requests), 1)
            self.assertEqual(len(self.follows), 0)
            self.assertFalse(_can_access_owner_setting(self.public_user, self.private_b, 'who_can_read'))

            # Requester profile view shows Waiting, not Tracking, and content remains hidden
            p_req = self.factory.get('/tm_profile/private_beta/')
            p_req.session = _FakeSession({'user_id': 'orbit_public'})
            p_res = profile_view(p_req, 'private_beta')
            self.assertContains(p_res, 'Waiting')
            self.assertContains(p_res, 'Waiting for Confirmation')
            self.assertNotContains(p_res, 'Secret Beta Post')

            # Cancel pending request by toggling again, then re-send
            cancel_res = json.loads(toggle_follow_view(req).content)
            self.assertEqual(cancel_res['action'], 'cancelled')
            self.assertEqual(len(self.requests), 0)
            re_res = json.loads(toggle_follow_view(req).content)
            self.assertEqual(re_res['action'], 'requested')

            # Owner notify_view & profile_view show Track Confirm & Re-Track options
            n_req = self.factory.get('/tm_notify/')
            n_req.session = _FakeSession({'user_id': 'private_beta'})
            n_res = notify_view(n_req)
            self.assertContains(n_res, 'Track Confirm')
            self.assertContains(n_res, 'Re-Track')

            bp_req = self.factory.get('/tm_profile/orbit_public/')
            bp_req.session = _FakeSession({'user_id': 'private_beta'})
            bp_res = profile_view(bp_req, 'orbit_public')
            self.assertContains(bp_res, 'Track Confirm')
            self.assertContains(bp_res, 'Re-Track')

            # 2. Private_beta taps Track Confirm -> requester added ONLY to followers (NOT following!), yet sees everything
            conf_req = self.factory.post(
                '/track_request/respond/',
                data=json.dumps({'requester_id': 'orbit_public', 'decision': 'confirm'}),
                content_type='application/json',
            )
            conf_req.session = _FakeSession({'user_id': 'private_beta'})
            conf_data = json.loads(respond_track_request_view(conf_req).content)
            self.assertEqual(conf_data['action'], 'confirmed')
            self.assertFalse(conf_data['i_follow_requester'])
            self.assertTrue(_is_follower(self.public_user, self.private_b))
            self.assertFalse(_is_follower(self.private_b, self.public_user))
            self.assertTrue(_can_access_owner_setting(self.public_user, self.private_b, 'who_can_read'))

            # Requester now sees private_beta's profile stats and posts
            p_after = profile_view(p_req, 'private_beta')
            self.assertContains(p_after, 'Tracking')
            self.assertNotContains(p_after, 'Orbit is Invisible')

            # 3. Dual Private IDs: private_alpha & private_beta BOTH require independent Track Confirm!
            a_to_b = self.factory.post(
                '/toggle_follow/',
                data=json.dumps({'target_user_id': 'private_beta'}),
                content_type='application/json',
            )
            a_to_b.session = _FakeSession({'user_id': 'private_alpha'})
            self.assertEqual(json.loads(toggle_follow_view(a_to_b).content)['action'], 'requested')

            b_conf_a = self.factory.post(
                '/track_request/respond/',
                data=json.dumps({'requester_id': 'private_alpha', 'decision': 'confirm'}),
                content_type='application/json',
            )
            b_conf_a.session = _FakeSession({'user_id': 'private_beta'})
            self.assertEqual(json.loads(respond_track_request_view(b_conf_a).content)['action'], 'confirmed')

            # Alpha can now see Beta, but Beta STILL cannot see Alpha until Beta Re-Tracks & Alpha confirms!
            self.assertTrue(_can_access_owner_setting(self.private_a, self.private_b, 'who_can_read'))
            self.assertFalse(_can_access_owner_setting(self.private_b, self.private_a, 'who_can_read'))

            b_retrack_a = self.factory.post(
                '/toggle_follow/',
                data=json.dumps({'target_user_id': 'private_alpha'}),
                content_type='application/json',
            )
            b_retrack_a.session = _FakeSession({'user_id': 'private_beta'})
            self.assertEqual(json.loads(toggle_follow_view(b_retrack_a).content)['action'], 'requested')
            self.assertFalse(_can_access_owner_setting(self.private_b, self.private_a, 'who_can_read'))

            a_conf_b = self.factory.post(
                '/track_request/respond/',
                data=json.dumps({'requester_id': 'private_beta', 'decision': 'confirm'}),
                content_type='application/json',
            )
            a_conf_b.session = _FakeSession({'user_id': 'private_alpha'})
            self.assertEqual(json.loads(respond_track_request_view(a_conf_b).content)['action'], 'confirmed')
            self.assertTrue(_can_access_owner_setting(self.private_b, self.private_a, 'who_can_read'))

            # Public account tracking stays immediate
            a_to_pub = self.factory.post(
                '/toggle_follow/',
                data=json.dumps({'target_user_id': 'orbit_public'}),
                content_type='application/json',
            )
            a_to_pub.session = _FakeSession({'user_id': 'private_alpha'})
            self.assertEqual(json.loads(toggle_follow_view(a_to_pub).content)['action'], 'followed')


class ExternalNotificationFeedTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.me = SimpleNamespace(pk=1, user_id='moon_me', first_name='Moon', last_name='Me')
        self.sender = SimpleNamespace(pk=2, user_id='moon_friend', first_name='Friend', last_name='Two')
        self.hidden_sender = SimpleNamespace(pk=3, user_id='moon_secret', first_name='Secret', last_name='Three')

    def test_sync_token_and_live_feed_support_token_and_privacy(self):
        anon_req = self.factory.get('/notifications/sync_token/')
        anon_req.session = _FakeSession({})
        anon_res = notification_sync_token_api(anon_req)
        self.assertEqual(anon_res.status_code, 200)
        self.assertFalse(json.loads(anon_res.content)['authenticated'])

        unauth_req = self.factory.get('/notifications/live_feed/')
        unauth_req.session = _FakeSession({})
        unauth_feed = live_notifications_feed_api(unauth_req)
        self.assertEqual(unauth_feed.status_code, 401)

        users_mgr = _MemRadioManager([self.me, self.sender, self.hidden_sender], lambda oid: {'pk': str(oid)}, UserProfile)
        notifs = [
            SimpleNamespace(
                id='n1',
                user_id='moon_me',
                display_id='moon_friend',
                sender_id=None,
                notification_type='FOLLOW_ALERT',
                message='started following you!',
                is_read=False,
                created_at=timezone.now(),
            ),
            SimpleNamespace(
                id='n2',
                user_id='moon_me',
                display_id='moon_friend',
                sender_id=None,
                notification_type='FOLLOW_ALERT',
                message='old read item',
                is_read=True,
                created_at=timezone.now() - timedelta(minutes=10),
            ),
        ]
        msgs = [
            SimpleNamespace(
                id='m1',
                sender=self.sender,
                receiver=self.me,
                body='Hello from MoonWay!',
                voice_note=None,
                video_note=None,
                post_media=None,
                is_read=False,
                vanish_on_seen=False,
                timestamp=timezone.now(),
            ),
            SimpleNamespace(
                id='m2',
                sender=self.hidden_sender,
                receiver=self.me,
                body='Top secret text',
                voice_note=None,
                video_note=None,
                post_media=None,
                is_read=False,
                vanish_on_seen=False,
                timestamp=timezone.now() - timedelta(seconds=5),
            ),
        ]
        hidden_chats = [SimpleNamespace(owner=self.me, partner=self.hidden_sender)]
        grp = SimpleNamespace(
            id='grp1',
            name='Moon Crew',
            members=[self.me, self.sender],
            created_at=timezone.now() - timedelta(hours=2),
            member_blocks={},
        )
        read_states = [SimpleNamespace(group=grp, user=self.me, last_read_at=timezone.now() - timedelta(minutes=5))]
        gmsgs = [
            SimpleNamespace(
                id='gm1',
                group=grp,
                sender=self.sender,
                body='Hey team, live radio starts now!',
                image=None,
                voice_note=None,
                video_note=None,
                is_system=False,
                timestamp=timezone.now() - timedelta(seconds=2),
            ),
            SimpleNamespace(
                id='gm2',
                group=grp,
                sender=self.sender,
                body='Old read message',
                image=None,
                voice_note=None,
                video_note=None,
                is_system=False,
                timestamp=timezone.now() - timedelta(minutes=10),
            ),
            SimpleNamespace(
                id='gm3',
                group=grp,
                sender=self.me,
                body='My own message',
                image=None,
                voice_note=None,
                video_note=None,
                is_system=False,
                timestamp=timezone.now(),
            ),
        ]

        with patch('core.views.UserProfile.objects', users_mgr), \
             patch('core.views.Notification.objects', _MemRadioManager(notifs, lambda oid: {}, Notification)), \
             patch('core.views.Message.objects', _MemRadioManager(msgs, lambda oid: {}, Message)), \
             patch('core.views.HiddenPersonalChat.objects', _MemRadioManager(hidden_chats, lambda oid: {}, HiddenPersonalChat)), \
             patch('core.views.Group.objects', _MemRadioManager([grp], lambda oid: {}, Group)), \
             patch('core.views.GroupReadState.objects', _MemRadioManager(read_states, lambda oid: {}, GroupReadState)), \
             patch('core.views.GroupMessage.objects', _MemRadioManager(gmsgs, lambda oid: {}, GroupMessage)):
            tok_req = self.factory.get('/notifications/sync_token/')
            tok_req.session = _FakeSession({'user_id': 'moon_me'})
            tok_data = json.loads(notification_sync_token_api(tok_req).content)
            self.assertTrue(tok_data['authenticated'])
            token = tok_data['token']

            # Background Android worker calls live_feed using X-Moon-Notif-Token without WebView cookies
            feed_req = self.factory.get('/notifications/live_feed/', HTTP_X_MOON_NOTIF_TOKEN=token)
            feed_req.session = _FakeSession({})
            feed_res = live_notifications_feed_api(feed_req)
            self.assertEqual(feed_res.status_code, 200)
            feed_data = json.loads(feed_res.content)
            self.assertEqual(feed_data['unread_count'], 4)
            ids = [item['id'] for item in feed_data['items']]
            self.assertIn('notif:n1', ids)
            self.assertNotIn('notif:n2', ids)
            self.assertIn('msg:m1', ids)
            self.assertIn('msg:m2', ids)
            self.assertIn('grp:gm1', ids)
            self.assertNotIn('grp:gm2', ids)
            self.assertNotIn('grp:gm3', ids)

            grp_item = next(item for item in feed_data['items'] if item['id'] == 'grp:gm1')
            self.assertEqual(grp_item['title'], 'Moon Crew (@moon_friend)')
            self.assertEqual(grp_item['target_url'], '/group_chat/grp1/')

            hidden_item = next(item for item in feed_data['items'] if item['id'] == 'msg:m2')
            self.assertEqual(hidden_item['body'], 'Sent you a new message')
            self.assertNotIn('Top secret text', hidden_item['body'])

    def test_moon_dialogs_syncs_android_notifications_channel(self):
        import pathlib
        content = (pathlib.Path(settings.BASE_DIR) / 'static' / 'js' / 'moon_dialogs.js').read_text(encoding='utf-8')
        self.assertIn('window.MoonNotifications', content)
        self.assertIn('/notifications/sync_token/', content)
        self.assertIn('/notifications/live_feed/', content)
        self.assertIn('showLiveDisplayBanner', content)
        self.assertIn('moon-live-banner', content)

    def test_live_feed_formats_story_replies_profile_shares_and_naive_timestamps(self):
        from datetime import datetime
        from .views import live_notifications_feed_api, notification_sync_token_api
        from .models import UserProfile, Notification, Message, HiddenPersonalChat, Group, GroupReadState, GroupMessage

        users_mgr = _MemRadioManager([self.me, self.sender], lambda oid: {'pk': str(oid)}, UserProfile)
        msgs = [
            SimpleNamespace(
                id='ms1',
                sender=self.sender,
                receiver=self.me,
                body='moon-story:67abcdef0123456789abcdef\nReplied to your story: Nice pic!',
                post_media=None,
                voice_note=None,
                video_note=None,
                vanish_on_seen=False,
                is_read=False,
                timestamp=datetime(2026, 12, 10, 12, 5, 0),
            ),
            SimpleNamespace(
                id='mp1',
                sender=self.sender,
                receiver=self.me,
                body='moon-profile:nidhus_1',
                post_media=None,
                voice_note=None,
                video_note=None,
                vanish_on_seen=False,
                is_read=False,
                timestamp=datetime(2026, 12, 10, 12, 0, 0),
            ),
        ]

        with patch('core.views.UserProfile.objects', users_mgr), \
             patch('core.views.Notification.objects', _MemRadioManager([], lambda oid: {}, Notification)), \
             patch('core.views.Message.objects', _MemRadioManager(msgs, lambda oid: {}, Message)), \
             patch('core.views.HiddenPersonalChat.objects', _MemRadioManager([], lambda oid: {}, HiddenPersonalChat)), \
             patch('core.views.Group.objects', _MemRadioManager([], lambda oid: {}, Group)), \
             patch('core.views.GroupReadState.objects', _MemRadioManager([], lambda oid: {}, GroupReadState)), \
             patch('core.views.GroupMessage.objects', _MemRadioManager([], lambda oid: {}, GroupMessage)):
            tok_req = self.factory.get('/notifications/sync_token/')
            tok_req.session = _FakeSession({'user_id': 'moon_me'})
            token = json.loads(notification_sync_token_api(tok_req).content)['token']

            feed_req = self.factory.get('/notifications/live_feed/', HTTP_X_MOON_NOTIF_TOKEN=token)
            feed_req.session = _FakeSession({})
            feed_res = live_notifications_feed_api(feed_req)
            self.assertEqual(feed_res.status_code, 200)
            items = json.loads(feed_res.content)['items']
            story_item = next(i for i in items if i['id'] == 'msg:ms1')
            profile_item = next(i for i in items if i['id'] == 'msg:mp1')
            self.assertEqual(story_item['body'], 'Replied to your story: Nice pic!')
            self.assertEqual(profile_item['body'], 'Shared @nidhus_1 profile with you')


class TalkRoomAndPersonalChatTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_chat_templates_include_animated_clicks_and_fast_navigation(self):
        import pathlib
        from django.contrib.staticfiles import finders
        self.assertIsNotNone(finders.find('js/moon_chat_fx.js'))
        fx_js = (pathlib.Path(settings.BASE_DIR) / 'static' / 'js' / 'moon_chat_fx.js').read_text(encoding='utf-8')
        for marker in ('MoonChatFX', 'moon-fx-layer', 'moon-fx-flat', 'moon-fx-ring', 'moon-fx-spark', 'moon-back-kick', 'moon-icon-pop', 'openModal'):
            self.assertIn(marker, fx_js)

        base = pathlib.Path(settings.BASE_DIR) / 'templates' / 'core'
        talk_html = (base / 'TM talk room.html').read_text(encoding='utf-8')
        personal_html = (base / 'TM personal_chat.html').read_text(encoding='utf-8')
        group_html = (base / 'group_chat.html').read_text(encoding='utf-8')
        open_chat_html = (base / 'TM open_chat.html').read_text(encoding='utf-8')
        personal_setting_html = (base / 'TM persoanl chat setting.html').read_text(encoding='utf-8')
        group_setting_html = (base / 'gp_chat_setting.html').read_text(encoding='utf-8')

        for html in (talk_html, personal_html, group_html):
            self.assertIn('touch-action: manipulation', html)
            self.assertIn('moon-tap-ripple', html)

        for html in (talk_html, personal_html, group_html, open_chat_html, personal_setting_html, group_setting_html):
            self.assertIn('js/moon_chat_fx.js', html)
            self.assertIn('moon-orb-btn', html)
            self.assertIn('attachDelegatedTaps', html)

        self.assertIn('navigateChatUrl', talk_html)
        self.assertIn("navigateChatUrl('/open_chat/', this, event, 'open')", talk_html)
        self.assertIn('openGroupModalAnimated', talk_html)
        self.assertIn('pageshow', talk_html)
        self.assertIn('triggerChatTapEffect', personal_html)
        self.assertIn('is-sending', personal_html)
        self.assertIn('navigateGroupUrl', group_html)

    def test_missing_chat_partner_redirects_cleanly_and_null_lock_stays_unlocked(self):
        from .views import verify_chat_lock
        me = SimpleNamespace(pk=1, user_id='me_user', chat_lock_type=None, chat_lock_value=None)
        users_mgr = _MemRadioManager([me], lambda oid: {'pk': str(oid)}, UserProfile)

        with patch('core.views.UserProfile.objects', users_mgr):
            req = self.factory.get('/personal_chat/missing_user/')
            req.session = _FakeSession({'user_id': 'me_user'})
            res = personal_chat(req, 'missing_user')
            self.assertEqual(res.status_code, 302)

            lock_req = self.factory.get('/verify_chat_lock/')
            lock_req.session = _FakeSession({'user_id': 'me_user'})
            lock_res = verify_chat_lock(lock_req)
            self.assertEqual(lock_res.status_code, 200)
            self.assertFalse(json.loads(lock_res.content)['is_protected'])

    def test_profile_posts_template_has_fullscreen_heart_celebration(self):
        import pathlib
        show_post_html = (pathlib.Path(settings.BASE_DIR) / 'templates' / 'core' / 'TM show post.html').read_text(encoding='utf-8')
        for marker in (
            'moonFullScreenHeartStage',
            'flyFullScreenHeart',
            'scatterFullScreenHeart',
            'heart-screen-aura',
            'like-burst-ring',
        ):
            self.assertIn(marker, show_post_html)

    def test_tm_enters_keeps_contained_blur_orbs_smaller_than_login_box(self):
        import pathlib
        enters_html = (pathlib.Path(settings.BASE_DIR) / 'templates' / 'core' / 'TM enters.html').read_text(encoding='utf-8')
        for marker in ('login-orbs', 'orb-violet', 'orb-cyan', 'orb-pink', 'moon-auth-modal', 'loginCardEnter'):
            self.assertIn(marker, enters_html)
        self.assertNotIn('.container::before', enters_html)
        self.assertNotIn('.container::after', enters_html)

    def test_tm_reset_renders_moon_glass_card_and_steps(self):
        import pathlib
        reset_html = (pathlib.Path(settings.BASE_DIR) / 'templates' / 'core' / 'TM reset.html').read_text(encoding='utf-8')
        for marker in ('reset-orbs', 'moon-back-orb', 'step-dots', 'resetCardEnter', 'moon-reset-badge'):
            self.assertIn(marker, reset_html)
        self.assertNotIn('Algerian', reset_html)


class ProfileFeedShareAndSpeedTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.me = SimpleNamespace(
            pk=1, user_id='alpha_me', first_name='Alpha', last_name='One',
            profile_picture=None, is_private=False, who_can_read='all_over',
            who_can_like='all_over', who_can_see_like='all_over',
            who_can_comment='all_over', who_can_share='all_over',
            who_can_message='all_over', who_can_story='all_over',
            who_can_story_comment='all_over', chat_lock_type='unlocked',
            chat_lock_value='', blocked_users=_MemRadioManager([], lambda oid: {}), blocked_by_me=_MemRadioManager([], lambda oid: {}),
        )
        self.mate_tracker = SimpleNamespace(
            pk=2, user_id='tracker_bob', first_name='Bob', last_name='Moon',
            profile_picture=None, is_private=False, who_can_read='all_over',
            who_can_message='all_over', blocked_users=_MemRadioManager([], lambda oid: {}), blocked_by_me=_MemRadioManager([], lambda oid: {}),
        )
        self.mate_encoded = SimpleNamespace(
            pk=3, user_id='Parth jain', first_name='Parth', last_name='Jain',
            profile_picture=None, is_private=False, who_can_read='all_over',
            who_can_message='all_over', blocked_users=_MemRadioManager([], lambda oid: {}), blocked_by_me=_MemRadioManager([], lambda oid: {}),
        )
        self.blocked_noone = SimpleNamespace(
            pk=4, user_id='closed_user', first_name='Closed', last_name='Acc',
            profile_picture=None, is_private=False, who_can_read='all_over',
            who_can_message='no_one', blocked_users=_MemRadioManager([], lambda oid: {}), blocked_by_me=_MemRadioManager([], lambda oid: {}),
        )

    def test_can_access_owner_setting_short_circuits_public_all_over_without_follow_queries(self):
        with patch('core.views._is_follower') as mock_follow:
            allowed = _can_access_owner_setting(self.me, self.mate_tracker, 'who_can_read', cache={})
            self.assertTrue(allowed)
            mock_follow.assert_not_called()

    def test_share_moon_mates_api_includes_trackers_dm_partners_and_filters_no_one(self):
        from .views import _get_moon_mates_for_user
        users_mgr = _MemRadioManager(
            [self.me, self.mate_tracker, self.mate_encoded, self.blocked_noone],
            lambda oid: {'pk': str(oid)}, UserProfile,
        )
        follows = [SimpleNamespace(follower_id='tracker_bob', following_id='alpha_me')]
        follows_mgr = _MemRadioManager(follows, lambda oid: {}, follower_following)
        msgs = [
            SimpleNamespace(sender=self.me, sender_id=1, receiver=self.mate_encoded, receiver_id=3, timestamp=timezone.now()),
        ]
        msgs_mgr = _MemRadioManager(msgs, lambda oid: {}, Message)
        block_mgr = _MemRadioManager([], lambda oid: {}, BlockList)

        with patch('core.views.UserProfile.objects', users_mgr), \
             patch('core.views.follower_following.objects', follows_mgr), \
             patch('core.views.Message.objects', msgs_mgr), \
             patch('core.views.BlockList.objects', block_mgr):
            mates = _get_moon_mates_for_user(self.me, include_public_fallback=True)
            mate_ids = [m.user_id for m in mates]
            self.assertIn('tracker_bob', mate_ids)
            self.assertIn('Parth jain', mate_ids)
            self.assertNotIn('closed_user', mate_ids)

            req = self.factory.get('/api/share_moon_mates/?q=Parth')
            req.session = _FakeSession({'user_id': 'alpha_me'})
            res = share_moon_mates_api(req)
            self.assertEqual(res.status_code, 200)
            payload = json.loads(res.content)
            self.assertEqual([m['user_id'] for m in payload['mates']], ['Parth jain'])

    def test_api_send_profile_link_decodes_url_encoded_handle_and_saves_message(self):
        users_mgr = _MemRadioManager(
            [self.me, self.mate_tracker, self.mate_encoded],
            lambda oid: {'pk': str(oid)}, UserProfile,
        )
        follows_mgr = _MemRadioManager([], lambda oid: {}, follower_following)
        block_mgr = _MemRadioManager([], lambda oid: {}, BlockList)
        messages_store = []
        msgs_mgr = _MemRadioManager(messages_store, lambda oid: {}, Message)
        notif_store = []
        notif_mgr = _MemRadioManager(notif_store, lambda oid: {}, Notification)

        with patch('core.views.UserProfile.objects', users_mgr), \
             patch('core.views.follower_following.objects', follows_mgr), \
             patch('core.views.BlockList.objects', block_mgr), \
             patch('core.views.Message.objects', msgs_mgr), \
             patch('core.views.Notification.objects', notif_mgr):
            req = self.factory.post(
                '/api/send_link/',
                data=json.dumps({
                    'receiver_id': 'tracker_bob',
                    'link': 'https://moon-run-mmdg.onrender.com/tm_profile/Parth%20jain/',
                }),
                content_type='application/json',
            )
            req.session = _FakeSession({'user_id': 'alpha_me'})
            res = api_send_profile_link(req)
            self.assertEqual(res.status_code, 200)
            payload = json.loads(res.content)
            self.assertEqual(payload['shared_user_id'], 'Parth jain')
            self.assertEqual(len(messages_store), 1)
            self.assertEqual(messages_store[0].body, 'moon-profile:Parth jain')

            bad_req = self.factory.post('/api/send_link/', data=b'{bad', content_type='application/json')
            bad_req.session = _FakeSession({'user_id': 'alpha_me'})
            bad_res = api_send_profile_link(bad_req)
            self.assertEqual(bad_res.status_code, 400)

    def test_feed_profile_and_show_post_render_moon_mate_share_and_optimistic_clicks(self):
        import pathlib
        base = pathlib.Path(settings.BASE_DIR) / 'templates' / 'core'
        feed_html = (base / 'TM feed.html').read_text(encoding='utf-8')
        profile_html = (base / 'TM Profile.html').read_text(encoding='utf-8')
        show_post_html = (base / 'TM show post.html').read_text(encoding='utf-8')
        send_prof_html = (base / 'TM_send_profile.html').read_text(encoding='utf-8')

        for marker in ('feed-share-sheet', 'feed-share-search', 'showFeedToast', 'api/share_moon_mates', 'Instant 0ms optimistic'):
            self.assertIn(marker, feed_html)
        for marker in ('Send to Moon Mates', 'openChatShare()', 'sharePanelStatus', 'navigateFastProfile', '0ms optimistic follow UI update'):
            self.assertIn(marker, profile_html)
        for marker in ('sheet-share-orbit', 'Share within Moon Orbit', '@{{ comment.author.user_id }}', 'post-share-search'):
            self.assertIn(marker, show_post_html)
        self.assertNotIn('@{{ comment.user.user_id }}', show_post_html)
        for html in (feed_html, profile_html, show_post_html, send_prof_html):
            self.assertIn('keepalive: true', html)
            self.assertIn('View in Chat', html)

        personal_chat_html = (base / 'TM personal_chat.html').read_text(encoding='utf-8')
        talk_html = (base / 'TM talk room.html').read_text(encoding='utf-8')
        self.assertIn('data-latest-msg-id', personal_chat_html)
        self.assertIn('hasNewMessages', personal_chat_html)
        self.assertIn('event.persisted', personal_chat_html)
        self.assertIn('event.persisted', talk_html)

    def test_rendered_feed_profile_show_post_and_send_profile_views_have_zero_template_errors(self):
        post_obj = SimpleNamespace(
            id='507f1f77bcf86cd799439011', pk='507f1f77bcf86cd799439011',
            author=self.mate_tracker, post_caption='Orbit check',
            post_image=SimpleNamespace(url='/media/test.jpg'), media_type='image',
            allow_stars=True, total_stars=2, total_likes=1,
            likes=_MemRadioManager([], lambda oid: {}),
            comments=_MemRadioManager([], lambda oid: {}),
            shares=_MemRadioManager([], lambda oid: {}),
            created_at=timezone.now(),
        )
        users_mgr = _MemRadioManager(
            [self.me, self.mate_tracker, self.mate_encoded],
            lambda oid: {'pk': str(oid)}, UserProfile,
        )
        follows_mgr = _MemRadioManager(
            [SimpleNamespace(follower_id='alpha_me', following_id='tracker_bob')],
            lambda oid: {}, follower_following,
        )
        posts_mgr = _MemRadioManager([post_obj], lambda oid: {}, UserPost)
        empty_mgr = _MemRadioManager([], lambda oid: {})

        with patch('core.views.get_object_or_404', side_effect=lambda cls, **kw: cls.objects.get(**kw)), \
             patch('core.views.UserProfile.objects', users_mgr), \
             patch('core.views.follower_following.objects', follows_mgr), \
             patch('core.views.UserPost.objects', posts_mgr), \
             patch('core.views.PostComment.objects', empty_mgr), \
             patch('core.views.PostShare.objects', empty_mgr), \
             patch('core.views.PostStar.objects', empty_mgr), \
             patch('core.views.PostLike.objects', empty_mgr), \
             patch('core.views.SavedPost.objects', empty_mgr), \
             patch('core.views.Story.objects', empty_mgr), \
             patch('core.views.Notification.objects', empty_mgr), \
             patch('core.views.Message.objects', empty_mgr), \
             patch('core.views.Group.objects', empty_mgr), \
             patch('core.views.BlockList.objects', empty_mgr), \
             patch('core.views.TrackRequest.objects', empty_mgr), \
             patch('core.views.Product.objects', empty_mgr), \
             patch('core.views.QA_Session.objects', empty_mgr), \
             patch('core.views.VoiceNote.objects', empty_mgr), \
             patch('core.views.MemoryFolder.objects', empty_mgr), \
             patch('core.views.StoryMemory.objects', empty_mgr):
            feed_req = self.factory.get('/tm_feed_area/')
            feed_req.session = _FakeSession({'user_id': 'alpha_me'})
            feed_res = tm_feed_area_view(feed_req)
            self.assertEqual(feed_res.status_code, 200)
            self.assertContains(feed_res, 'Orbit Share · Moon Mates')
            self.assertContains(feed_res, '@tracker_bob')

            prof_req = self.factory.get('/tm_profile/tracker_bob/')
            prof_req.session = _FakeSession({'user_id': 'alpha_me'})
            prof_res = profile_view(prof_req, 'tracker_bob')
            self.assertEqual(prof_res.status_code, 200)
            self.assertContains(prof_res, 'Send to Moon Mates')
            self.assertContains(prof_res, '@Parth jain')

            sp_req = self.factory.get('/show_user_posts/tracker_bob/')
            sp_req.session = _FakeSession({'user_id': 'alpha_me'})
            sp_res = show_user_posts(sp_req, 'tracker_bob')
            self.assertEqual(sp_res.status_code, 200)
            self.assertContains(sp_res, 'Share within Moon Orbit')
            self.assertContains(sp_res, '@tracker_bob')

            from .views import send_profile_page
            spp_req = self.factory.get('/send_profile_to/?target_url=/tm_profile/tracker_bob/')
            spp_req.session = _FakeSession({'user_id': 'alpha_me'})
            spp_res = send_profile_page(spp_req)
            self.assertEqual(spp_res.status_code, 200)
            self.assertContains(spp_res, 'sendNow(this,')

    def test_shared_post_and_profile_save_before_notification_and_appear_in_personal_chat(self):
        post_obj = SimpleNamespace(
            id='507f1f77bcf86cd799439011', pk='507f1f77bcf86cd799439011',
            author=self.mate_tracker, post_caption='Visible In Chat',
            post_image=SimpleNamespace(url='/media/chatpost.jpg'), media_type='image',
        )
        users_mgr = _MemRadioManager(
            [self.me, self.mate_tracker, self.mate_encoded],
            lambda oid: {'pk': str(oid)}, UserProfile,
        )
        posts_mgr = _MemRadioManager([post_obj], lambda oid: {}, UserPost)
        follows_mgr = _MemRadioManager([], lambda oid: {}, follower_following)
        block_mgr = _MemRadioManager([], lambda oid: {}, BlockList)
        messages_store = []
        msgs_mgr = _MemRadioManager(
            messages_store,
            lambda oid: {
                'id': str(oid), 'timestamp': timezone.now(),
                'is_read': False, 'is_seen': False, 'is_pinned': False,
                'post_media': SimpleNamespace(name=''), 'audio_file': SimpleNamespace(name=''),
                'video_note': SimpleNamespace(name=''), 'voice_note': SimpleNamespace(name=''),
            },
            Message,
        )
        shares_mgr = _MemRadioManager([], lambda oid: {}, PostShare)
        empty_mgr = _MemRadioManager([], lambda oid: {})

        with patch('core.views.UserProfile.objects', users_mgr), \
             patch('core.views.UserPost.objects', posts_mgr), \
             patch('core.views.follower_following.objects', follows_mgr), \
             patch('core.views.BlockList.objects', block_mgr), \
             patch('core.views.Message.objects', msgs_mgr), \
             patch('core.views.PostShare.objects', shares_mgr), \
             patch('core.views.Notification.objects', empty_mgr), \
             patch('core.views.HiddenPersonalChat.objects', empty_mgr), \
             patch('core.views.SavedChatMessage.objects', empty_mgr), \
             patch('core.views._create_notification', side_effect=RuntimeError('notif failure')):
            post_share_req = self.factory.post(
                '/share_post/',
                data=json.dumps({'post_id': str(post_obj.id), 'receiver_id': 'tracker_bob'}),
                content_type='application/json',
            )
            post_share_req.session = _FakeSession({'user_id': 'alpha_me'})
            post_share_res = share_post_direct(post_share_req)
            self.assertEqual(post_share_res.status_code, 200)
            self.assertEqual(json.loads(post_share_res.content)['chat_url'], '/personal_chat/tracker_bob/')

            prof_share_req = self.factory.post(
                '/api/send_link/',
                data=json.dumps({
                    'receiver_id': 'tracker_bob',
                    'profile_user_id': 'Parth jain',
                    'link': '/tm_profile/Parth%20jain/',
                }),
                content_type='application/json',
            )
            prof_share_req.session = _FakeSession({'user_id': 'alpha_me'})
            prof_share_res = api_send_profile_link(prof_share_req)
            self.assertEqual(prof_share_res.status_code, 200)
            self.assertEqual(json.loads(prof_share_res.content)['chat_url'], '/personal_chat/tracker_bob/')

            self.assertEqual(len(messages_store), 2)
            chat_req = self.factory.get('/personal_chat/tracker_bob/')
            chat_req.session = _FakeSession({'user_id': 'alpha_me'})
            chat_res = personal_chat(chat_req, 'tracker_bob')
            self.assertEqual(chat_res.status_code, 200)
            self.assertEqual(chat_res.get('Cache-Control'), 'private, no-store')
            self.assertContains(chat_res, 'Visible In Chat')
            self.assertContains(chat_res, '/show_user_posts/tracker_bob/?post_id=507f1f77bcf86cd799439011')
            self.assertContains(chat_res, '/tm_profile/Parth jain/')
            self.assertContains(chat_res, '@Parth jain')

            seen_req = self.factory.get('/personal_chat/tracker_bob/seen_status/')
            seen_req.session = _FakeSession({'user_id': 'alpha_me'})
            seen_res = personal_chat_seen_status(seen_req, 'tracker_bob')
            self.assertEqual(seen_res.status_code, 200)
            seen_payload = json.loads(seen_res.content)
            self.assertEqual(seen_payload['message_count'], 2)
            self.assertTrue(seen_payload['latest_message_id'])

    def test_talk_room_renders_relative_message_times_on_chat_list_side(self):
        now = timezone.now()
        msg_recent = SimpleNamespace(
            id='m1', sender=self.mate_tracker, sender_id=2, receiver=self.me, receiver_id=1,
            body='Just sent', timestamp=now - timedelta(minutes=5), is_read=False,
        )
        msg_older = SimpleNamespace(
            id='m2', sender=self.me, sender_id=1, receiver=self.mate_encoded, receiver_id=3,
            body='Earlier', timestamp=now - timedelta(hours=3), is_read=True,
        )
        users_mgr = _MemRadioManager(
            [self.me, self.mate_tracker, self.mate_encoded],
            lambda oid: {'pk': str(oid)}, UserProfile,
        )
        msgs_mgr = _MemRadioManager([msg_recent, msg_older], lambda oid: {}, Message)
        empty_mgr = _MemRadioManager([], lambda oid: {})

        from .views import talk_view
        with patch('core.views.UserProfile.objects', users_mgr), \
             patch('core.views.Message.objects', msgs_mgr), \
             patch('core.views.HiddenPersonalChat.objects', empty_mgr), \
             patch('core.views.Group.objects', empty_mgr), \
             patch('core.views.follower_following.objects', empty_mgr):
            req = self.factory.get('/chat_mate/')
            req.session = _FakeSession({'user_id': 'alpha_me'})
            res = talk_view(req)
            self.assertEqual(res.status_code, 200)
            self.assertContains(res, 'recent-mate-time')
            self.assertContains(res, '5m ago')
            self.assertContains(res, '3h ago')
            self.assertContains(res, 'data-time-iso=')
            self.assertContains(res, 'formatRelativeChatTime')

    def test_share_post_and_profile_to_group_renders_cards_in_group_chat(self):
        from .views import (
            api_send_profile_link,
            group_chat_view,
            profile_view,
            send_profile_page,
            share_moon_mates_api,
            share_post_direct,
            show_user_posts,
            tm_feed_area_view,
        )

        group_id = '507f1f77bcf86cd799439022'
        outsider = SimpleNamespace(
            id=9, pk=9, user_id='outsider_sam', first_name='Sam', last_name='Out',
            bio='', mood='', hobbies='', interests='', is_private=False,
            who_can_read='everyone', dp=None, blocked_users=_MemRadioQS([], []),
            profile_picture=SimpleNamespace(url='/static/TMimage1/dd.png'),
        )
        group_obj = SimpleNamespace(
            id=group_id,
            pk=group_id,
            name='Moon Squad GP',
            dp=None,
            created_by=self.me,
            created_at=timezone.now(),
            member_blocks={},
            admin_ids=['alpha_me'],
            members=_MemRadioQS([self.me, self.mate_tracker], [self.me, self.mate_tracker]),
        )
        post_obj = SimpleNamespace(
            id='507f1f77bcf86cd799439011',
            pk='507f1f77bcf86cd799439011',
            author=self.mate_tracker,
            post_caption='Group Post Preview',
            post_image=SimpleNamespace(url='/media/grouppost.jpg'),
            media_type='image',
            likes=_MemRadioQS([], []),
            created_at=timezone.now(),
        )
        users_mgr = _MemRadioManager(
            [self.me, self.mate_tracker, self.mate_encoded, outsider],
            lambda oid: {'pk': str(oid)}, UserProfile,
        )
        posts_mgr = _MemRadioManager([post_obj], lambda oid: {}, UserPost)
        groups_mgr = _MemRadioManager([group_obj], lambda oid: {'pk': str(oid)}, Group)
        group_messages_store = []
        group_msgs_mgr = _MemRadioManager(
            group_messages_store,
            lambda oid: {
                'id': str(oid),
                'timestamp': timezone.now(),
                'is_system': False,
                'media': SimpleNamespace(name=''),
                'video_note': SimpleNamespace(name=''),
                'voice_note': SimpleNamespace(name=''),
            },
            GroupMessage,
        )
        read_states_mgr = _MemRadioManager([], lambda oid: {}, GroupReadState)
        empty_mgr = _MemRadioManager([], lambda oid: {})

        from contextlib import ExitStack
        with ExitStack() as stack:
            for target, new_obj in [
                ('core.views.get_object_or_404', lambda cls_or_qs, **kw: (cls_or_qs.objects if hasattr(cls_or_qs, 'objects') else cls_or_qs).get(**kw)),
                ('core.views.UserProfile.objects', users_mgr),
                ('core.views.UserPost.objects', posts_mgr),
                ('core.views.Group.objects', groups_mgr),
                ('core.views.GroupMessage.objects', group_msgs_mgr),
                ('core.views.GroupReadState.objects', read_states_mgr),
                ('core.views.PostShare.objects', empty_mgr),
                ('core.views.PostLike.objects', empty_mgr),
                ('core.views.PostStar.objects', empty_mgr),
                ('core.views.PostComment.objects', empty_mgr),
                ('core.views.SavedPost.objects', empty_mgr),
                ('core.views.BlockList.objects', empty_mgr),
                ('core.views.follower_following.objects', empty_mgr),
                ('core.views.TrackRequest.objects', empty_mgr),
                ('core.views.Notification.objects', empty_mgr),
                ('core.views.Story.objects', empty_mgr),
                ('core.views.StoryMemory.objects', empty_mgr),
                ('core.views.MemoryFolder.objects', empty_mgr),
                ('core.views.Product.objects', empty_mgr),
                ('core.views.QA_Session.objects', empty_mgr),
                ('core.views.VoiceNote.objects', empty_mgr),
                ('core.views.Message.objects', empty_mgr),
                ('core.views.ActiveVoiceRecording.objects', empty_mgr),
                ('core.views.SavedChatMessage.objects', empty_mgr),
                ('core.views.HiddenPersonalChat.objects', empty_mgr),
            ]:
                if target == 'core.views.get_object_or_404':
                    stack.enter_context(patch(target, side_effect=new_obj))
                else:
                    stack.enter_context(patch(target, new_obj))
            # 1. Non-member cannot share post or profile to group (403)
            denied_post_req = self.factory.post(
                '/share_post/',
                data=json.dumps({'post_id': str(post_obj.id), 'group_id': group_id}),
                content_type='application/json',
            )
            denied_post_req.session = _FakeSession({'user_id': 'outsider_sam'})
            self.assertEqual(share_post_direct(denied_post_req).status_code, 403)

            denied_prof_req = self.factory.post(
                '/api/send_link/',
                data=json.dumps({'group_id': group_id, 'profile_user_id': 'Parth jain', 'link': '/tm_profile/Parth%20jain/'}),
                content_type='application/json',
            )
            denied_prof_req.session = _FakeSession({'user_id': 'outsider_sam'})
            self.assertEqual(api_send_profile_link(denied_prof_req).status_code, 403)

            # 2. Member shares post & profile into group
            post_req = self.factory.post(
                '/share_post/',
                data=json.dumps({'post_id': str(post_obj.id), 'group_id': group_id}),
                content_type='application/json',
            )
            post_req.session = _FakeSession({'user_id': 'alpha_me'})
            post_res = share_post_direct(post_req)
            self.assertEqual(post_res.status_code, 200)
            self.assertEqual(json.loads(post_res.content)['chat_url'], f'/group_chat/{group_id}/')

            prof_req = self.factory.post(
                '/api/send_link/',
                data=json.dumps({'group_id': group_id, 'profile_user_id': 'Parth jain', 'link': '/tm_profile/Parth%20jain/'}),
                content_type='application/json',
            )
            prof_req.session = _FakeSession({'user_id': 'alpha_me'})
            prof_res = api_send_profile_link(prof_req)
            self.assertEqual(prof_res.status_code, 200)
            self.assertEqual(json.loads(prof_res.content)['chat_url'], f'/group_chat/{group_id}/')
            self.assertEqual(len(group_messages_store), 2)

            # 3. Group chat renders shared post + shared profile cards with private, no-store
            gc_req = self.factory.get(f'/group_chat/{group_id}/')
            gc_req.session = _FakeSession({'user_id': 'alpha_me'})
            gc_res = group_chat_view(gc_req, group_id)
            self.assertEqual(gc_res.status_code, 200)
            self.assertEqual(gc_res.get('Cache-Control'), 'private, no-store')
            self.assertContains(gc_res, 'share-card')
            self.assertContains(gc_res, 'Group Post Preview')
            self.assertContains(gc_res, f'/show_user_posts/tracker_bob/?post_id={post_obj.id}')
            self.assertContains(gc_res, '/tm_profile/Parth jain/')
            self.assertContains(gc_res, '@Parth jain')

            # 4. API & share sheets expose Groups (GP) tab and handlers
            api_req = self.factory.get('/api/share_moon_mates/')
            api_req.session = _FakeSession({'user_id': 'alpha_me'})
            api_res = share_moon_mates_api(api_req)
            self.assertEqual(api_res.status_code, 200)
            api_data = json.loads(api_res.content)
            self.assertEqual(api_data['groups'][0]['id'], group_id)
            self.assertEqual(api_data['groups'][0]['name'], 'Moon Squad GP')

            feed_req = self.factory.get('/feed/')
            feed_req.session = _FakeSession({'user_id': 'alpha_me'})
            feed_res = tm_feed_area_view(feed_req)
            self.assertEqual(feed_res.status_code, 200)
            self.assertContains(feed_res, 'Groups (GP)')
            self.assertContains(feed_res, 'sendGroupPostShare')

            prof_page_req = self.factory.get('/tm_profile/tracker_bob/')
            prof_page_req.session = _FakeSession({'user_id': 'alpha_me'})
            prof_page_res = profile_view(prof_page_req, 'tracker_bob')
            self.assertEqual(prof_page_res.status_code, 200)
            self.assertContains(prof_page_res, 'Groups (GP)')
            self.assertContains(prof_page_res, 'sendProfileToGroup')

            posts_page_req = self.factory.get('/show_user_posts/tracker_bob/')
            posts_page_req.session = _FakeSession({'user_id': 'alpha_me'})
            posts_page_res = show_user_posts(posts_page_req, 'tracker_bob')
            self.assertEqual(posts_page_res.status_code, 200)
            self.assertContains(posts_page_res, 'Groups (GP)')
            self.assertContains(posts_page_res, 'sendPostShareToGroup')

            send_page_req = self.factory.get('/send-profile-to/')
            send_page_req.session = _FakeSession({'user_id': 'alpha_me'})
            send_page_res = send_profile_page(send_page_req)
            self.assertEqual(send_page_res.status_code, 200)
            self.assertContains(send_page_res, 'Groups (GP)')
            self.assertContains(send_page_res, 'sendNowToGroup')


class ListenVoiceInteractionsTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.owner = SimpleNamespace(
            id=11, pk=11, user_id='voice_owner', first_name='Voice', last_name='Owner',
            is_private=False, who_can_read='all_over', who_can_like='all_over',
            who_can_comment='all_over', who_can_share='all_over', who_can_message='all_over',
            profile_picture=None, blocked_users=_MemRadioQS([]),
        )
        self.listener = SimpleNamespace(
            id=12, pk=12, user_id='listener_amy', first_name='Amy', last_name='Listen',
            is_private=False, who_can_read='all_over', who_can_like='all_over',
            who_can_comment='all_over', who_can_share='all_over', who_can_message='all_over',
            profile_picture=None, blocked_users=_MemRadioQS([]),
        )
        self.friend = SimpleNamespace(
            id=13, pk=13, user_id='friend_joe', first_name='Joe', last_name='Mate',
            is_private=False, who_can_read='all_over', who_can_like='all_over',
            who_can_comment='all_over', who_can_share='all_over', who_can_message='all_over',
            profile_picture=None, blocked_users=_MemRadioQS([]),
        )
        self.outsider = SimpleNamespace(
            id=14, pk=14, user_id='outsider_zack', first_name='Zack', last_name='Out',
            is_private=False, who_can_read='all_over', who_can_like='all_over',
            who_can_comment='all_over', who_can_share='all_over', who_can_message='all_over',
            profile_picture=None, blocked_users=_MemRadioQS([]),
        )

    def test_other_user_likes_records_voice_comment_and_shares_to_gp_and_chat(self):
        from contextlib import ExitStack
        from django.core.files.uploadedfile import SimpleUploadedFile
        from .models import VoiceNoteComment, VoiceNoteLike
        from .views import (
            group_chat_view,
            personal_chat,
            share_voice_note_api,
            toggle_voice_like_api,
            voice_comments_api,
        )

        voice_id = '507f1f77bcf86cd799439055'
        voice_obj = SimpleNamespace(
            id=voice_id,
            pk=voice_id,
            user=self.owner,
            user_id=self.owner.pk,
            audio_file=SimpleNamespace(name='voice_notes/owner_clip.webm', url='/media/voice_notes/owner_clip.webm'),
            created_at=timezone.now(),
        )
        group_id = '507f1f77bcf86cd799439066'
        group_obj = SimpleNamespace(
            id=group_id,
            pk=group_id,
            name='Moon Voice GP',
            dp=None,
            created_by=self.listener,
            created_at=timezone.now(),
            member_blocks={},
            admin_ids=['listener_amy'],
            members=_MemRadioQS([self.listener, self.friend], [self.listener, self.friend]),
        )

        likes_store = []
        comments_store = []
        group_msgs_store = []
        dm_msgs_store = []
        users_mgr = _MemRadioManager(
            [self.owner, self.listener, self.friend, self.outsider],
            lambda oid: {'pk': str(oid)}, UserProfile,
        )
        voices_mgr = _MemRadioManager([voice_obj], lambda oid: {'pk': str(oid)}, VoiceNote)
        likes_mgr = _MemRadioManager(likes_store, lambda oid: {'id': str(oid)}, VoiceNoteLike)
        comments_mgr = _MemRadioManager(
            comments_store,
            lambda oid: {
                'id': str(oid),
                'created_at': timezone.now(),
                'audio_file': SimpleNamespace(name='voice_comments/reply.webm', url='/media/voice_comments/reply.webm'),
            },
            VoiceNoteComment,
        )
        groups_mgr = _MemRadioManager([group_obj], lambda oid: {'pk': str(oid)}, Group)
        group_msgs_mgr = _MemRadioManager(
            group_msgs_store,
            lambda oid: {
                'id': str(oid), 'timestamp': timezone.now(), 'is_system': False,
                'media': SimpleNamespace(name=''), 'video_note': SimpleNamespace(name=''),
                'voice_note': SimpleNamespace(name=''), 'image': SimpleNamespace(name=''),
            },
            GroupMessage,
        )
        dm_msgs_mgr = _MemRadioManager(
            dm_msgs_store,
            lambda oid: {
                'id': str(oid), 'timestamp': timezone.now(), 'is_read': False, 'is_seen': False,
                'is_pinned': False, 'vanish_on_seen': False,
                'post_media': None, 'audio_file': None, 'video_note': None, 'voice_note': None,
            },
            Message,
        )
        read_states_mgr = _MemRadioManager([], lambda oid: {}, GroupReadState)
        empty_mgr = _MemRadioManager([], lambda oid: {})

        with ExitStack() as stack:
            for target, new_obj in [
                ('core.views.UserProfile.objects', users_mgr),
                ('core.views.VoiceNote.objects', voices_mgr),
                ('core.views.VoiceNoteLike.objects', likes_mgr),
                ('core.views.VoiceNoteComment.objects', comments_mgr),
                ('core.views.Group.objects', groups_mgr),
                ('core.views.GroupMessage.objects', group_msgs_mgr),
                ('core.views.GroupReadState.objects', read_states_mgr),
                ('core.views.Message.objects', dm_msgs_mgr),
                ('core.views.follower_following.objects', empty_mgr),
                ('core.views.TrackRequest.objects', empty_mgr),
                ('core.views.BlockList.objects', empty_mgr),
                ('core.views.Notification.objects', empty_mgr),
                ('core.views.HiddenPersonalChat.objects', empty_mgr),
                ('core.views.SavedChatMessage.objects', empty_mgr),
            ]:
                stack.enter_context(patch(target, new_obj))

            # 1. Listen Voice page renders Like, Voice Comment Recorder & GP/Chat Share UI
            page_req = self.factory.get('/listen_voice/')
            page_req.session = _FakeSession({'user_id': 'listener_amy'})
            page_res = voice_search_view(page_req)
            self.assertEqual(page_res.status_code, 200)
            self.assertEqual(page_res.get('Cache-Control'), 'private, no-store')
            self.assertContains(page_res, '@voice_owner')
            self.assertContains(page_res, 'toggleVoiceLike')
            self.assertContains(page_res, 'toggleVoiceCommentRecorder')
            self.assertContains(page_res, 'MediaRecorder')
            self.assertNotContains(page_res, 'voiceCommentTextInput')
            self.assertContains(page_res, 'Moon Voice GP')
            self.assertContains(page_res, 'sendVoiceToGroup')
            self.assertContains(page_res, 'sendVoiceToChat')

            # 2. Other user (listener_amy) likes & unlikes the voice recording
            like_req = self.factory.post(
                '/toggle_voice_like/',
                data=json.dumps({'voice_id': voice_id}),
                content_type='application/json',
            )
            like_req.session = _FakeSession({'user_id': 'listener_amy'})
            like_res = toggle_voice_like_api(like_req)
            self.assertEqual(like_res.status_code, 200)
            like_data = json.loads(like_res.content)
            self.assertTrue(like_data['liked'])
            self.assertEqual(like_data['likes_count'], 1)

            unlike_res = toggle_voice_like_api(like_req)
            self.assertEqual(unlike_res.status_code, 200)
            unlike_data = json.loads(unlike_res.content)
            self.assertFalse(unlike_data['liked'])
            self.assertEqual(unlike_data['likes_count'], 0)

            # 3. Text-only comments are rejected; recorded voice comments succeed
            text_only_req = self.factory.post(
                f'/voice_comments/{voice_id}/',
                data=json.dumps({'text': 'Text not allowed'}),
                content_type='application/json',
            )
            text_only_req.session = _FakeSession({'user_id': 'listener_amy'})
            self.assertEqual(voice_comments_api(text_only_req, voice_id).status_code, 400)

            clip = SimpleUploadedFile('reply.webm', b'OggS-mock-audio', content_type='video/webm;codecs=opus')
            comment_post_req = self.factory.post(
                f'/voice_comments/{voice_id}/',
                data={'audio': clip, 'text': 'Should be stripped', 'duration': '3.5'},
            )
            comment_post_req.session = _FakeSession({'user_id': 'listener_amy'})
            comment_post_res = voice_comments_api(comment_post_req, voice_id)
            self.assertEqual(comment_post_res.status_code, 200)
            comment_payload = json.loads(comment_post_res.content)
            self.assertEqual(comment_payload['comment_count'], 1)
            self.assertEqual(comment_payload['comment']['user'], 'listener_amy')
            self.assertEqual(comment_payload['comment']['text'], '')
            self.assertTrue(comment_payload['comment']['audio_url'])

            comment_get_req = self.factory.get(f'/voice_comments/{voice_id}/')
            comment_get_req.session = _FakeSession({'user_id': 'listener_amy'})
            comment_get_res = voice_comments_api(comment_get_req, voice_id)
            self.assertEqual(comment_get_res.status_code, 200)
            self.assertEqual(len(json.loads(comment_get_res.content)['comments']), 1)

            # 4. Non-member outsider blocked from group share (403)
            denied_req = self.factory.post(
                '/share_voice_note/',
                data=json.dumps({'voice_id': voice_id, 'group_id': group_id}),
                content_type='application/json',
            )
            denied_req.session = _FakeSession({'user_id': 'outsider_zack'})
            self.assertEqual(share_voice_note_api(denied_req).status_code, 403)

            # 5. Share voice recording (+ note) into Group (GP) & Specific Personal Chat
            gp_share_req = self.factory.post(
                '/share_voice_note/',
                data=json.dumps({'voice_id': voice_id, 'group_id': group_id, 'note': 'Listen in GP!'}),
                content_type='application/json',
            )
            gp_share_req.session = _FakeSession({'user_id': 'listener_amy'})
            gp_share_res = share_voice_note_api(gp_share_req)
            self.assertEqual(gp_share_res.status_code, 200)
            self.assertEqual(json.loads(gp_share_res.content)['chat_url'], f'/group_chat/{group_id}/')
            self.assertEqual(len(group_msgs_store), 2)
            self.assertEqual(group_msgs_store[0].body, f'moon-voice:{voice_id}')
            self.assertEqual(group_msgs_store[1].body, 'Listen in GP!')

            dm_share_req = self.factory.post(
                '/share_voice_note/',
                data=json.dumps({'voice_id': voice_id, 'receiver_id': 'friend_joe', 'note': 'Listen in DM!'}),
                content_type='application/json',
            )
            dm_share_req.session = _FakeSession({'user_id': 'listener_amy'})
            dm_share_res = share_voice_note_api(dm_share_req)
            self.assertEqual(dm_share_res.status_code, 200)
            self.assertEqual(json.loads(dm_share_res.content)['chat_url'], '/personal_chat/friend_joe/')
            self.assertEqual(len(dm_msgs_store), 2)
            self.assertEqual(dm_msgs_store[0].body, f'moon-voice:{voice_id}')
            self.assertEqual(dm_msgs_store[1].body, 'Listen in DM!')

            # 6. Group Chat & Personal Chat render Shared Voice Recording audio card + Open link
            gc_req = self.factory.get(f'/group_chat/{group_id}/')
            gc_req.session = _FakeSession({'user_id': 'listener_amy'})
            gc_res = group_chat_view(gc_req, group_id)
            self.assertEqual(gc_res.status_code, 200)
            self.assertContains(gc_res, 'Shared Voice Recording')
            self.assertContains(gc_res, '/media/voice_notes/owner_clip.webm')
            self.assertContains(gc_res, f'/listen_voice/#voice-{voice_id}')
            self.assertContains(gc_res, 'Listen in GP!')

            dm_req = self.factory.get('/personal_chat/friend_joe/')
            dm_req.session = _FakeSession({'user_id': 'listener_amy'})
            dm_res = personal_chat(dm_req, 'friend_joe')
            self.assertEqual(dm_res.status_code, 200)
            self.assertContains(dm_res, 'Shared Voice Recording')
            self.assertContains(dm_res, '/media/voice_notes/owner_clip.webm')
            self.assertContains(dm_res, f'/listen_voice/#voice-{voice_id}')
            self.assertContains(dm_res, 'Listen in DM!')


class StartRadioShowInteractionsTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.host = SimpleNamespace(
            id=21, pk=21, user_id='radio_host', first_name='Host', last_name='Moon',
            is_private=False, who_can_radio='all_over', who_can_like='all_over',
            who_can_comment='all_over', who_can_share='all_over', who_can_message='all_over',
            profile_picture=None, blocked_users=_MemRadioQS([]),
        )
        self.listener = SimpleNamespace(
            id=22, pk=22, user_id='radio_listener', first_name='Listener', last_name='Star',
            is_private=False, who_can_radio='all_over', who_can_like='all_over',
            who_can_comment='all_over', who_can_share='all_over', who_can_message='all_over',
            profile_picture=None, blocked_users=_MemRadioQS([]),
        )
        self.friend = SimpleNamespace(
            id=23, pk=23, user_id='radio_mate', first_name='Mate', last_name='Sky',
            is_private=False, who_can_radio='all_over', who_can_like='all_over',
            who_can_comment='all_over', who_can_share='all_over', who_can_message='all_over',
            profile_picture=None, blocked_users=_MemRadioQS([]),
        )
        self.outsider = SimpleNamespace(
            id=24, pk=24, user_id='radio_outsider', first_name='Out', last_name='Sider',
            is_private=False, who_can_radio='all_over', who_can_like='all_over',
            who_can_comment='all_over', who_can_share='all_over', who_can_message='all_over',
            profile_picture=None, blocked_users=_MemRadioQS([]),
        )

    def test_start_radio_shows_like_voice_comment_share_and_direct_show_open(self):
        from contextlib import ExitStack
        from django.core.files.uploadedfile import SimpleUploadedFile
        from .models import LiveRadioShowLike, LiveRadioVoiceComment
        from .views import (
            group_chat_view,
            open_radio_show_view,
            personal_chat,
            radio_voice_comments_api,
            share_radio_show_api,
            toggle_radio_show_like_api,
        )

        live_room_id = '507f1f77bcf86cd799439071'
        posted_room_id = '507f1f77bcf86cd799439072'
        live_room = SimpleNamespace(
            id=live_room_id, pk=live_room_id, host=self.host, host_id=self.host.pk,
            title='Midnight Live Waves', description='Live jam right now',
            status=LiveRadioRoom.STATUS_LIVE, blocked_user_ids=[],
            created_at=timezone.now(), posted_at=None, ended_at=None,
        )
        posted_room = SimpleNamespace(
            id=posted_room_id, pk=posted_room_id, host=self.host, host_id=self.host.pk,
            title='Aurora Replay Show', description='Posted replay show',
            status=LiveRadioRoom.STATUS_POSTED, blocked_user_ids=[],
            created_at=timezone.now(), posted_at=timezone.now(), ended_at=timezone.now(),
        )
        group_id = '507f1f77bcf86cd799439073'
        group_obj = SimpleNamespace(
            id=group_id, pk=group_id, name='Moon Radio GP', dp=None,
            created_by=self.listener, created_at=timezone.now(),
            member_blocks={}, admin_ids=['radio_listener'],
            members=_MemRadioQS([self.listener, self.friend], [self.listener, self.friend]),
        )

        likes_store = []
        comments_store = []
        group_msgs_store = []
        dm_msgs_store = []

        users_mgr = _MemRadioManager(
            [self.host, self.listener, self.friend, self.outsider],
            lambda oid: {'pk': str(oid)}, UserProfile,
        )
        rooms_mgr = _MemRadioManager([live_room, posted_room], lambda oid: {'pk': str(oid)}, LiveRadioRoom)
        likes_mgr = _MemRadioManager(likes_store, lambda oid: {'id': str(oid)}, LiveRadioShowLike)
        comments_mgr = _MemRadioManager(
            comments_store,
            lambda oid: {
                'id': str(oid),
                'created_at': timezone.now(),
                'audio_file': SimpleNamespace(name='radio_voice_comments/reply.webm', url='/media/radio_voice_comments/reply.webm'),
            },
            LiveRadioVoiceComment,
        )
        groups_mgr = _MemRadioManager([group_obj], lambda oid: {'pk': str(oid)}, Group)
        group_msgs_mgr = _MemRadioManager(
            group_msgs_store,
            lambda oid: {
                'id': str(oid), 'timestamp': timezone.now(), 'is_system': False,
                'media': SimpleNamespace(name=''), 'video_note': SimpleNamespace(name=''),
                'voice_note': SimpleNamespace(name=''), 'image': SimpleNamespace(name=''),
            },
            GroupMessage,
        )
        dm_msgs_mgr = _MemRadioManager(
            dm_msgs_store,
            lambda oid: {
                'id': str(oid), 'timestamp': timezone.now(), 'is_read': False, 'is_seen': False,
                'is_pinned': False, 'vanish_on_seen': False,
                'post_media': None, 'audio_file': None, 'video_note': None, 'voice_note': None,
            },
            Message,
        )
        read_states_mgr = _MemRadioManager([], lambda oid: {}, GroupReadState)
        empty_mgr = _MemRadioManager([], lambda oid: {})

        with ExitStack() as stack:
            for target, new_obj in [
                ('core.views.UserProfile.objects', users_mgr),
                ('core.views.LiveRadioRoom.objects', rooms_mgr),
                ('core.views.LiveRadioSegment.objects', empty_mgr),
                ('core.views.LiveRadioParticipant.objects', empty_mgr),
                ('core.views.LiveRadioShowLike.objects', likes_mgr),
                ('core.views.LiveRadioVoiceComment.objects', comments_mgr),
                ('core.views.Group.objects', groups_mgr),
                ('core.views.GroupMessage.objects', group_msgs_mgr),
                ('core.views.GroupReadState.objects', read_states_mgr),
                ('core.views.Message.objects', dm_msgs_mgr),
                ('core.views.follower_following.objects', empty_mgr),
                ('core.views.TrackRequest.objects', empty_mgr),
                ('core.views.BlockList.objects', empty_mgr),
                ('core.views.Notification.objects', empty_mgr),
                ('core.views.HiddenPersonalChat.objects', empty_mgr),
                ('core.views.SavedChatMessage.objects', empty_mgr),
            ]:
                stack.enter_context(patch(target, new_obj))
            stack.enter_context(patch('core.views.get_object_or_404', side_effect=LiveRadioTests._fake_get_object_or_404))

            # 1. Start Radio Shows renders Live + Posted shows, advanced animations, voice-only comments & GP/Chat Share
            sr_req = self.factory.get(f'/start_radio/?show={posted_room_id}&autoplay=1')
            sr_req.session = _FakeSession({'user_id': 'radio_listener'})
            sr_res = start_radio_view(sr_req)
            self.assertEqual(sr_res.status_code, 200)
            self.assertEqual(sr_res.get('Cache-Control'), 'private, no-store')
            self.assertContains(sr_res, 'Midnight Live Waves')
            self.assertContains(sr_res, 'Tune In Live')
            self.assertContains(sr_res, 'Aurora Replay Show')
            self.assertContains(sr_res, 'triggerAdvancedRadioBurst')
            self.assertContains(sr_res, 'fx-shockwave')
            self.assertContains(sr_res, 'radio-eq-bars')
            self.assertContains(sr_res, 'toggleRadioVoiceRecorder')
            self.assertContains(sr_res, 'Moon Radio GP')
            self.assertContains(sr_res, 'sendRadioToGroup')
            self.assertContains(sr_res, 'sendRadioToChat')
            self.assertContains(sr_res, 'spotlight-active')

            # 2. Like / Unlike radio show
            like_req = self.factory.post(
                '/radio/like/',
                data=json.dumps({'room_id': posted_room_id}),
                content_type='application/json',
            )
            like_req.session = _FakeSession({'user_id': 'radio_listener'})
            like_data = json.loads(toggle_radio_show_like_api(like_req).content)
            self.assertTrue(like_data['liked'])
            self.assertEqual(like_data['likes_count'], 1)
            unlike_data = json.loads(toggle_radio_show_like_api(like_req).content)
            self.assertFalse(unlike_data['liked'])
            self.assertEqual(unlike_data['likes_count'], 0)

            # 3. Text-only comment rejected (400), recorded voice comment succeeds (200) & lists
            text_req = self.factory.post(
                f'/radio/voice_comments/{posted_room_id}/',
                data=json.dumps({'text': 'Text blocked'}),
                content_type='application/json',
            )
            text_req.session = _FakeSession({'user_id': 'radio_listener'})
            self.assertEqual(radio_voice_comments_api(text_req, posted_room_id).status_code, 400)

            clip = SimpleUploadedFile('radio_reply.webm', b'OggS-radio-audio', content_type='video/webm;codecs=opus')
            vc_req = self.factory.post(
                f'/radio/voice_comments/{posted_room_id}/',
                data={'audio': clip, 'duration': '4.2'},
            )
            vc_req.session = _FakeSession({'user_id': 'radio_listener'})
            vc_res = radio_voice_comments_api(vc_req, posted_room_id)
            self.assertEqual(vc_res.status_code, 200)
            vc_data = json.loads(vc_res.content)
            self.assertEqual(vc_data['comment_count'], 1)
            self.assertEqual(vc_data['comment']['user'], 'radio_listener')
            self.assertTrue(vc_data['comment']['audio_url'])

            vc_get_req = self.factory.get(f'/radio/voice_comments/{posted_room_id}/')
            vc_get_req.session = _FakeSession({'user_id': 'radio_listener'})
            self.assertEqual(len(json.loads(radio_voice_comments_api(vc_get_req, posted_room_id).content)['comments']), 1)

            # 4. Non-member blocked (403); member shares Live & Posted shows to Group (GP) & Specific Chat
            denied_req = self.factory.post(
                '/radio/share/',
                data=json.dumps({'room_id': live_room_id, 'group_id': group_id}),
                content_type='application/json',
            )
            denied_req.session = _FakeSession({'user_id': 'radio_outsider'})
            self.assertEqual(share_radio_show_api(denied_req).status_code, 403)

            gp_req = self.factory.post(
                '/radio/share/',
                data=json.dumps({'room_id': live_room_id, 'group_id': group_id, 'note': 'Join live now!'}),
                content_type='application/json',
            )
            gp_req.session = _FakeSession({'user_id': 'radio_listener'})
            gp_res = share_radio_show_api(gp_req)
            self.assertEqual(gp_res.status_code, 200)
            gp_json = json.loads(gp_res.content)
            self.assertEqual(gp_json['chat_url'], f'/group_chat/{group_id}/')
            self.assertEqual(gp_json['open_url'], f'/radio/open/{live_room_id}/')

            dm_req = self.factory.post(
                '/radio/share/',
                data=json.dumps({'room_id': posted_room_id, 'receiver_id': 'radio_mate'}),
                content_type='application/json',
            )
            dm_req.session = _FakeSession({'user_id': 'radio_listener'})
            dm_res = share_radio_show_api(dm_req)
            self.assertEqual(dm_res.status_code, 200)
            self.assertEqual(json.loads(dm_res.content)['open_url'], f'/radio/open/{posted_room_id}/')

            # 5. Group Chat & Personal Chat render clickable card jumping straight to Live / Show!
            gc_req = self.factory.get(f'/group_chat/{group_id}/')
            gc_req.session = _FakeSession({'user_id': 'radio_listener'})
            gc_res = group_chat_view(gc_req, group_id)
            self.assertEqual(gc_res.status_code, 200)
            self.assertContains(gc_res, f'/radio/open/{live_room_id}/')
            self.assertContains(gc_res, 'Midnight Live Waves')
            self.assertContains(gc_res, 'Tune In Live')
            self.assertContains(gc_res, 'Join live now!')

            pc_req = self.factory.get('/personal_chat/radio_mate/')
            pc_req.session = _FakeSession({'user_id': 'radio_listener'})
            pc_res = personal_chat(pc_req, 'radio_mate')
            self.assertEqual(pc_res.status_code, 200)
            self.assertContains(pc_res, f'/radio/open/{posted_room_id}/')
            self.assertContains(pc_res, 'Aurora Replay Show')

            # 6. Clicking open_radio_show_view jumps straight to /radio/?room=<live_id> or /start_radio/?show=<posted_id>&autoplay=1
            open_live_req = self.factory.get(f'/radio/open/{live_room_id}/')
            open_live_req.session = _FakeSession({'user_id': 'radio_listener'})
            open_live_res = open_radio_show_view(open_live_req, live_room_id)
            self.assertEqual(open_live_res.status_code, 302)
            self.assertEqual(open_live_res.url, f'/radio/?room={live_room_id}')

            open_posted_req = self.factory.get(f'/radio/open/{posted_room_id}/')
            open_posted_req.session = _FakeSession({'user_id': 'radio_listener'})
            open_posted_res = open_radio_show_view(open_posted_req, posted_room_id)
            self.assertEqual(open_posted_res.status_code, 302)
            self.assertEqual(open_posted_res.url, f'/start_radio/?show={posted_room_id}&autoplay=1#show-{posted_room_id}')


class ResponsiveSizeAndUniqueGroupUiTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_global_responsive_guard_and_oversized_template_fixes(self):
        import pathlib

        dialogs_js = (pathlib.Path(settings.BASE_DIR) / 'static' / 'js' / 'moon_dialogs.js').read_text(encoding='utf-8')
        for marker in (
            'ensureViewportAndLayoutGuard',
            'moon-responsive-guard-style',
            'overflow-x:clip',
            'text-size-adjust:100%',
            'maximum-scale=1.0, user-scalable=no, viewport-fit=cover',
        ):
            self.assertIn(marker, dialogs_js)

        middleware_py = (pathlib.Path(settings.BASE_DIR) / 'core' / 'middleware.py').read_text(encoding='utf-8')
        self.assertIn('moon_dialogs.js?v=5', middleware_py)

        templates_root = pathlib.Path(settings.BASE_DIR) / 'templates'
        loading_html = (templates_root / 'core' / 'TM loading.html').read_text(encoding='utf-8')
        self.assertIn('initial-scale=1.0, maximum-scale=1.0, user-scalable=no, viewport-fit=cover', loading_html)
        self.assertNotIn('width: 550px;', loading_html)
        self.assertNotIn('scale(1.5)', loading_html)
        self.assertIn('width: min(92vw, 460px);', loading_html)

        notify_html = (templates_root / 'core' / 'TM notify.html').read_text(encoding='utf-8')
        self.assertIn('@keyframes moon-spin {\n    from { transform: rotate(0deg); }\n    to { transform: rotate(360deg); }\n}', notify_html)
        self.assertIn('overflow-x: clip;', notify_html)

        feed_html = (templates_root / 'core' / 'TM feed.html').read_text(encoding='utf-8')
        profile_html = (templates_root / 'core' / 'TM Profile.html').read_text(encoding='utf-8')
        voice_html = (templates_root / 'core' / 'TM voice.html').read_text(encoding='utf-8')
        create_pads_html = (templates_root / 'core' / 'TM Create Pads.html').read_text(encoding='utf-8')
        self.assertIn('width: min(calc(100vw - 16px), 320px);', feed_html)
        self.assertIn('width: min(calc(100vw - 24px), 310px);', profile_html)
        self.assertIn('width: min(calc(100vw - 16px), 320px);', profile_html)
        self.assertIn('width: min(calc(100vw - 24px), 310px);', voice_html)
        self.assertIn('clamp(24px, 7vw, 40px)', create_pads_html)

        for name in (
            'TM learn more career at moon.html',
            'TM learn more comm guidelines.html',
            'TM learn more pay and earn.html',
            'TM learn more privacy policy.html',
            'TM learn more security rodas.html',
        ):
            html = (templates_root / 'core2' / name).read_text(encoding='utf-8')
            self.assertIn('maximum-scale=1.0, user-scalable=no, viewport-fit=cover', html, msg=name)
            self.assertIn('clamp(1.55rem, 5.5vw, 2.25rem)', html, msg=name)

    def test_unique_animated_group_chat_and_settings_render_and_preserve_hooks(self):
        from .views import group_chat_settings, group_chat_view

        group_id = '507f1f77bcf86cd799439055'
        admin_user = SimpleNamespace(
            id=1, pk=1, user_id='orbit_admin', first_name='Orbit', last_name='Admin',
            profile_picture=SimpleNamespace(url='/static/TMimage1/dd.png'),
        )
        member_user = SimpleNamespace(
            id=2, pk=2, user_id='orbit_mate', first_name='Orbit', last_name='Mate',
            profile_picture=SimpleNamespace(url='/static/TMimage1/dd.png'),
        )
        members_qs = _MemRadioQS([admin_user, member_user], [admin_user, member_user])
        group_obj = SimpleNamespace(
            id=group_id,
            pk=group_id,
            name='Cosmic Creators',
            created_by=admin_user,
            admin_ids=['orbit_admin'],
            member_blocks={},
            dp=None,
            wallpaper=None,
            members=members_qs,
            messages=_MemRadioQS([], []),
        )
        groups_mgr = _MemRadioManager([group_obj], lambda oid: {'pk': str(oid)}, Group)
        users_mgr = _MemRadioManager([admin_user, member_user], lambda oid: {'pk': str(oid)}, UserProfile)
        empty_reads = _MemRadioManager([], lambda oid: {}, GroupReadState)
        empty_msgs = _MemRadioManager([], lambda oid: {'id': str(oid)}, GroupMessage)

        with patch('core.views.get_object_or_404', lambda cls, **kw: cls.objects.get(**kw)), \
             patch('core.views.Group.objects', groups_mgr), \
             patch('core.views.UserProfile.objects', users_mgr), \
             patch('core.views.GroupReadState.objects', empty_reads), \
             patch('core.views.GroupMessage.objects', empty_msgs):
            gc_req = self.factory.get(f'/group_chat/{group_id}/')
            gc_req.session = _FakeSession({'user_id': 'orbit_admin'})
            gc_res = group_chat_view(gc_req, group_id)
            self.assertEqual(gc_res.status_code, 200)
            for marker in (
                'moon-gp-screen',
                'moon-space-bg',
                'moon-gp-header',
                'moonCapsulePulse',
                'gpBubblePop',
                'moonNeonBeam',
                'media-backdrop',
                'panel-top-row',
                'height: min(56vh, 430px);',
                'height: 100vh;\n            height: 100dvh;',
                'local-message-time',
                'formatLocalGroupTimes',
                'chatBox.scrollTop = chatBox.scrollHeight',
                'navigateGroupUrl',
                'group_manage',
                'MoonChatFX',
            ):
                self.assertContains(gc_res, marker)

            import pathlib
            personal_chat_html = (pathlib.Path(settings.BASE_DIR) / 'templates' / 'core' / 'TM personal_chat.html').read_text(encoding='utf-8')
            for marker in ('media-backdrop', 'panel-top-row', 'height:min(56vh, 430px);', "loadMedia('emoji', p.querySelector('.tab'))"):
                self.assertIn(marker, personal_chat_html)

            gs_req = self.factory.get(f'/group_chat_settings/{group_id}/')
            gs_req.session = _FakeSession({'user_id': 'orbit_admin'})
            gs_res = group_chat_settings(gs_req, group_id)
            self.assertEqual(gs_res.status_code, 200)
            for marker in (
                'moon-setting-header',
                'hero-capsule-block',
                'moonCapsulePulse',
                'moonNeonBeam',
                'heroNameLive',
                'settingsForm',
                'wallpaperInput',
                'dpPreview',
                'toggle_block',
                'promote_admin',
                'remove_member',
                'navigateGroupSettings',
                'MoonChatFX',
            ):
                self.assertContains(gs_res, marker)


class ProfileLiveRadioAndSettingsHistoryTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_profile_live_radio_tab_and_settings_unposted_history(self):
        from contextlib import ExitStack
        from datetime import timedelta
        from .models import LiveRadioShowLike, LiveRadioVoiceComment
        from .views import (
            archive_unposted_radio_api,
            live_radio_history_view,
            post_live_radio_api,
            profile_view,
            settings_view,
        )

        creator = SimpleNamespace(
            id='507f1f77bcf86cd799439101',
            pk='507f1f77bcf86cd799439101',
            user_id='radio_creator',
            first_name='Radio',
            last_name='Creator',
            profile_picture=None,
            is_private=False,
            who_can_read='everyone',
            who_can_radio='all_over',
            who_can_like='everyone',
            who_can_comment='everyone',
            who_can_share='everyone',
            blocked_users=_MemRadioQS([]),
            website_link='',
        )
        other_user = SimpleNamespace(
            id='507f1f77bcf86cd799439102',
            pk='507f1f77bcf86cd799439102',
            user_id='other_listener',
            first_name='Other',
            last_name='Listener',
            profile_picture=None,
            is_private=False,
            who_can_read='everyone',
            who_can_radio='all_over',
            blocked_users=_MemRadioQS([]),
        )
        now = timezone.now()
        rooms_store = [
            _FakeRadioObject(
                [],
                id='507f1f77bcf86cd799439201',
                pk='507f1f77bcf86cd799439201',
                host=creator,
                title='Creator Live Broadcast',
                description='Streaming now',
                status=LiveRadioRoom.STATUS_LIVE,
                blocked_user_ids=[],
                created_at=now - timedelta(minutes=5),
                ended_at=None,
                posted_at=None,
            ),
            _FakeRadioObject(
                [],
                id='507f1f77bcf86cd799439202',
                pk='507f1f77bcf86cd799439202',
                host=creator,
                title='Creator Posted Show',
                description='Published episode',
                status=LiveRadioRoom.STATUS_POSTED,
                blocked_user_ids=[],
                created_at=now - timedelta(hours=2),
                ended_at=now - timedelta(hours=1),
                posted_at=now - timedelta(hours=1),
            ),
            _FakeRadioObject(
                [],
                id='507f1f77bcf86cd799439203',
                pk='507f1f77bcf86cd799439203',
                host=creator,
                title='Finished Unposted Room',
                description='Closed without posting',
                status=LiveRadioRoom.STATUS_ENDED,
                blocked_user_ids=[],
                created_at=now - timedelta(hours=3),
                ended_at=now - timedelta(hours=2),
                posted_at=None,
            ),
            _FakeRadioObject(
                [],
                id='507f1f77bcf86cd799439204',
                pk='507f1f77bcf86cd799439204',
                host=creator,
                title='To Be Archived Room',
                description='User clicked do not post',
                status=LiveRadioRoom.STATUS_ENDED,
                blocked_user_ids=[],
                created_at=now - timedelta(hours=4),
                ended_at=now - timedelta(hours=3),
                posted_at=None,
            ),
        ]
        for r in rooms_store:
            r._store = rooms_store

        segments_store = [
            _FakeRadioObject(
                [],
                id='507f1f77bcf86cd799439301',
                pk='507f1f77bcf86cd799439301',
                room=rooms_store[3],
                speaker=creator,
                seq=1,
                segment_type=LiveRadioSegment.TYPE_AUDIO,
                audio_file=SimpleNamespace(url='/media/radio_segments/unposted.webm'),
                message_text='',
                duration_seconds=12.0,
                created_at=now - timedelta(hours=3),
            ),
        ]
        rooms_mgr = _MemRadioManager(rooms_store, lambda oid: {'pk': str(oid)}, LiveRadioRoom)
        segments_mgr = _MemRadioManager(segments_store, lambda oid: {'pk': str(oid)}, LiveRadioSegment)
        users_mgr = _MemRadioManager([creator, other_user], lambda oid: {'pk': str(oid)}, UserProfile)
        empty_mgr = _MemRadioManager([], lambda oid: {})

        with ExitStack() as stack:
            for target, new_obj in [
                ('core.views.get_object_or_404', lambda cls_or_qs, **kw: (cls_or_qs.objects if hasattr(cls_or_qs, 'objects') else cls_or_qs).get(**kw)),
                ('core.views.UserProfile.objects', users_mgr),
                ('core.views.LiveRadioRoom.objects', rooms_mgr),
                ('core.views.LiveRadioSegment.objects', segments_mgr),
                ('core.views.LiveRadioParticipant.objects', _MemRadioManager([], lambda o: {}, LiveRadioParticipant)),
                ('core.views.LiveRadioShowLike.objects', _MemRadioManager([], lambda o: {}, LiveRadioShowLike)),
                ('core.views.LiveRadioVoiceComment.objects', _MemRadioManager([], lambda o: {}, LiveRadioVoiceComment)),
                ('core.views.UserPost.objects', empty_mgr),
                ('core.views.Product.objects', empty_mgr),
                ('core.views.QA_Session.objects', empty_mgr),
                ('core.views.VoiceNote.objects', empty_mgr),
                ('core.views.follower_following.objects', empty_mgr),
                ('core.views.TrackRequest.objects', empty_mgr),
                ('core.views.MemoryFolder.objects', empty_mgr),
                ('core.views.StoryMemory.objects', empty_mgr),
                ('core.views.Group.objects', empty_mgr),
                ('core.views.Message.objects', empty_mgr),
            ]:
                stack.enter_context(patch(target, new_obj))

            # 1. Non-host forbidden from archiving room
            bad_arch = self.factory.post('/radio/archive/507f1f77bcf86cd799439204/')
            bad_arch.session = _FakeSession({'user_id': 'other_listener'})
            self.assertEqual(archive_unposted_radio_api(bad_arch, '507f1f77bcf86cd799439204').status_code, 403)

            # 2. Host saves unposted room to Settings History (keeps room & audio segments)
            arch_req = self.factory.post('/radio/archive/507f1f77bcf86cd799439204/')
            arch_req.session = _FakeSession({'user_id': 'radio_creator'})
            arch_res = archive_unposted_radio_api(arch_req, '507f1f77bcf86cd799439204')
            self.assertEqual(arch_res.status_code, 200)
            self.assertEqual(json.loads(arch_res.content)['room']['status'], LiveRadioRoom.STATUS_SAVED_HISTORY)

            # 3. Profile page has LIVE RADIO tab showing only creator's live + posted shows
            prof_req = self.factory.get('/tm_profile/?tab=live_radio')
            prof_req.session = _FakeSession({'user_id': 'radio_creator'})
            prof_res = profile_view(prof_req)
            self.assertEqual(prof_res.status_code, 200)
            self.assertContains(prof_res, 'LIVE RADIO')
            self.assertContains(prof_res, 'id="content-live_radio"')
            self.assertContains(prof_res, 'padding-bottom: max(160px, calc(145px + env(safe-area-inset-bottom)));')
            self.assertContains(prof_res, 'Creator Live Broadcast')
            self.assertContains(prof_res, 'Creator Posted Show')
            self.assertNotContains(prof_res, 'Finished Unposted Room')
            self.assertNotContains(prof_res, 'To Be Archived Room')

            # 4. Settings menu contains Live Radio History box
            set_req = self.factory.get('/settings/')
            set_req.session = _FakeSession({'user_id': 'radio_creator'})
            set_res = settings_view(set_req)
            self.assertEqual(set_res.status_code, 200)
            self.assertContains(set_res, 'Live Radio History')
            self.assertContains(set_res, '/live_radio_history/')

            # 5. Live Radio History view lists unposted sessions & audio clips, not posted/live ones
            hist_req = self.factory.get('/live_radio_history/')
            hist_req.session = _FakeSession({'user_id': 'radio_creator'})
            hist_res = live_radio_history_view(hist_req)
            self.assertEqual(hist_res.status_code, 200)
            self.assertContains(hist_res, 'Finished Unposted Room')
            self.assertContains(hist_res, 'To Be Archived Room')
            self.assertContains(hist_res, '/media/radio_segments/unposted.webm')
            self.assertNotContains(hist_res, 'Creator Live Broadcast')
            self.assertNotContains(hist_res, 'Creator Posted Show')

            # 6. Posting an unposted history session moves it to Profile LIVE RADIO tab
            post_req = self.factory.post(
                '/radio/post/507f1f77bcf86cd799439204/',
                data=json.dumps({'title': 'Promoted From History'}),
                content_type='application/json',
            )
            post_req.session = _FakeSession({'user_id': 'radio_creator'})
            self.assertEqual(post_live_radio_api(post_req, '507f1f77bcf86cd799439204').status_code, 200)

            prof_after = profile_view(prof_req)
            self.assertContains(prof_after, 'Promoted From History')
            hist_after = live_radio_history_view(hist_req)
            self.assertNotContains(hist_after, 'Promoted From History')

        import pathlib
        radio_html = (pathlib.Path(settings.BASE_DIR) / 'templates' / 'core' / 'TM radio.html').read_text(encoding='utf-8')
        self.assertIn('/radio/archive/', radio_html)


class LiveRadioPermissionsAndSessionsTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_mic_policy_manual_allow_toggle_and_separate_voice_chat_sessions(self):
        from contextlib import ExitStack
        from .views import (
            join_live_radio_api,
            live_radio_state_api,
            radio_view,
            speak_live_radio_api,
            start_live_radio_api,
            update_live_radio_permissions_api,
        )

        host = SimpleNamespace(
            id='507f1f77bcf86cd799439501', pk='507f1f77bcf86cd799439501',
            user_id='call_host', first_name='Host', last_name='User',
            profile_picture=None, is_private=False, who_can_radio='all_over',
            blocked_users=_MemRadioQS([]),
        )
        guest = SimpleNamespace(
            id='507f1f77bcf86cd799439502', pk='507f1f77bcf86cd799439502',
            user_id='call_guest', first_name='Guest', last_name='User',
            profile_picture=None, is_private=False, who_can_radio='all_over',
            blocked_users=_MemRadioQS([]),
        )
        rooms_store = []
        parts_store = []
        segs_store = []
        rooms_mgr = _MemRadioManager(
            rooms_store,
            lambda oid: {
                '_id': oid, 'id': oid, 'pk': oid,
                'status': LiveRadioRoom.STATUS_LIVE,
                'mic_policy': LiveRadioRoom.MIC_EVERYONE,
                'allowed_speaker_ids': [], 'muted_chat_user_ids': [], 'blocked_user_ids': [],
                'created_at': timezone.now(), 'ended_at': None, 'posted_at': None,
            },
            LiveRadioRoom,
        )
        parts_mgr = _MemRadioManager(
            parts_store,
            lambda oid: {
                '_id': oid, 'id': oid, 'pk': oid,
                'state': LiveRadioParticipant.STATE_JOINED,
                'joined_at': timezone.now(), 'last_seen_at': timezone.now(),
            },
            LiveRadioParticipant,
        )
        segs_mgr = _MemRadioManager(
            segs_store,
            lambda oid: {
                '_id': oid, 'id': oid, 'pk': oid,
                'seq': len(segs_store) + 1, 'audio_file': None,
                'message_text': '', 'duration_seconds': 0.0, 'created_at': timezone.now(),
            },
            LiveRadioSegment,
        )
        users_mgr = _MemRadioManager([host, guest], lambda oid: {'pk': str(oid)}, UserProfile)

        with ExitStack() as stack:
            for target, new_obj in [
                ('core.views.get_object_or_404', lambda cls_or_qs, **kw: (cls_or_qs.objects if hasattr(cls_or_qs, 'objects') else cls_or_qs).get(**kw)),
                ('core.views.UserProfile.objects', users_mgr),
                ('core.views.LiveRadioRoom.objects', rooms_mgr),
                ('core.views.LiveRadioParticipant.objects', parts_mgr),
                ('core.views.LiveRadioSegment.objects', segs_mgr),
                ('core.views.BlockList.objects', _MemRadioManager([], lambda o: {})),
                ('core.views.follower_following.objects', _MemRadioManager([], lambda o: {})),
                ('core.views._can_access_owner_setting', lambda *a, **k: True),
            ]:
                stack.enter_context(patch(target, new_obj))

            # Render TM radio.html and verify 3 options + calling stream + split Voice/Chat sessions
            page_req = self.factory.get('/radio/')
            page_req.session = _FakeSession({'user_id': 'call_host'})
            page_res = radio_view(page_req)
            self.assertEqual(page_res.status_code, 200)
            for marker in (
                'Allow for Everyone',
                'Not for Anyone',
                'Choose Manually',
                'voiceSessionPanel',
                'chatSessionPanel',
                'switchSessionTab',
                'encodeWavFromPcm',
                'toggleUserPermission',
                'formatLocalRadioTime',
                'created_at_iso',
            ):
                self.assertContains(page_res, marker)

            # Host starts room in "none" (Not for Anyone) mode
            start_req = self.factory.post(
                '/radio/start/',
                data=json.dumps({'title': 'Calling Stage', 'mic_policy': LiveRadioRoom.MIC_NONE}),
                content_type='application/json',
            )
            start_req.session = _FakeSession({'user_id': 'call_host'})
            start_res = start_live_radio_api(start_req)
            self.assertEqual(start_res.status_code, 200)
            room_id = json.loads(start_res.content)['room']['id']

            # Guest joins
            join_req = self.factory.post(f'/radio/join/{room_id}/')
            join_req.session = _FakeSession({'user_id': 'call_guest'})
            join_data = json.loads(join_live_radio_api(join_req, room_id).content)
            self.assertFalse(join_data['room']['can_speak'])
            self.assertTrue(join_data['room']['can_chat'])

            # In "none" mode, guest mic blocked (403) while guest chat still allowed (200)
            clip1 = SimpleUploadedFile('c1.wav', b'RIFF0000WAVE', content_type='audio/wav')
            deny_mic_req = self.factory.post(f'/radio/speak/{room_id}/', data={'audio': clip1, 'duration': '1.8'})
            deny_mic_req.session = _FakeSession({'user_id': 'call_guest'})
            self.assertEqual(speak_live_radio_api(deny_mic_req, room_id).status_code, 403)

            chat_req = self.factory.post(
                f'/radio/speak/{room_id}/',
                data=json.dumps({'message_text': 'Can I speak?'}),
                content_type='application/json',
            )
            chat_req.session = _FakeSession({'user_id': 'call_guest'})
            self.assertEqual(speak_live_radio_api(chat_req, room_id).status_code, 200)

            # Non-host cannot change permissions (403)
            bad_perm = self.factory.post(
                f'/radio/permissions/{room_id}/',
                data=json.dumps({'mic_policy': LiveRadioRoom.MIC_EVERYONE}),
                content_type='application/json',
            )
            bad_perm.session = _FakeSession({'user_id': 'call_guest'})
            self.assertEqual(update_live_radio_permissions_api(bad_perm, room_id).status_code, 403)

            # Host switches to manual & allows guest mic ON
            allow_req = self.factory.post(
                f'/radio/permissions/{room_id}/',
                data=json.dumps({'mic_policy': LiveRadioRoom.MIC_MANUAL, 'target_user_id': 'call_guest', 'action': 'allow_mic'}),
                content_type='application/json',
            )
            allow_req.session = _FakeSession({'user_id': 'call_host'})
            allow_res = update_live_radio_permissions_api(allow_req, room_id)
            self.assertEqual(allow_res.status_code, 200)
            allow_room = json.loads(allow_res.content)['room']
            self.assertEqual(allow_room['mic_policy'], LiveRadioRoom.MIC_MANUAL)
            self.assertEqual(allow_room['voice_session_count'], 2)

            # State shows joined count + guest now has can_speak=True
            st_req = self.factory.get(f'/radio/state/{room_id}/')
            st_req.session = _FakeSession({'user_id': 'call_guest'})
            st_data = json.loads(live_radio_state_api(st_req, room_id).content)
            self.assertTrue(st_data['room']['can_speak'])
            guest_row = [p for p in st_data['participants'] if p['user_id'] == 'call_guest'][0]
            self.assertTrue(guest_row['can_speak'])
            self.assertTrue(guest_row['is_manual_mic'])

            # Guest streams continuous wav voice clip cleanly (200)
            clip2 = SimpleUploadedFile('c2.wav', b'RIFF0000WAVE', content_type='audio/wav')
            ok_mic_req = self.factory.post(f'/radio/speak/{room_id}/', data={'audio': clip2, 'duration': '1.9'})
            ok_mic_req.session = _FakeSession({'user_id': 'call_guest'})
            ok_mic_res = speak_live_radio_api(ok_mic_req, room_id)
            self.assertEqual(ok_mic_res.status_code, 200)
            ok_seg = json.loads(ok_mic_res.content)['segment']
            self.assertIn('+00:00', ok_seg['created_at_iso'])

            # Host revokes guest mic -> mic rejected (403) again, and host can mute/unmute chat too
            rev_req = self.factory.post(
                f'/radio/permissions/{room_id}/',
                data=json.dumps({'target_user_id': 'call_guest', 'action': 'revoke_mic'}),
                content_type='application/json',
            )
            rev_req.session = _FakeSession({'user_id': 'call_host'})
            self.assertEqual(update_live_radio_permissions_api(rev_req, room_id).status_code, 200)

            clip3 = SimpleUploadedFile('c3.wav', b'RIFF0000WAVE', content_type='audio/wav')
            revoked_mic_req = self.factory.post(f'/radio/speak/{room_id}/', data={'audio': clip3, 'duration': '1.8'})
            revoked_mic_req.session = _FakeSession({'user_id': 'call_guest'})
            self.assertEqual(speak_live_radio_api(revoked_mic_req, room_id).status_code, 403)

            mute_chat_req = self.factory.post(
                f'/radio/permissions/{room_id}/',
                data=json.dumps({'target_user_id': 'call_guest', 'action': 'mute_chat'}),
                content_type='application/json',
            )
            mute_chat_req.session = _FakeSession({'user_id': 'call_host'})
            self.assertEqual(update_live_radio_permissions_api(mute_chat_req, room_id).status_code, 200)
            self.assertEqual(speak_live_radio_api(chat_req, room_id).status_code, 403)










