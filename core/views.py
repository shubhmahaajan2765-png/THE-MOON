from unittest import result
from django import core
import pymongo
from bson import ObjectId
from datetime import date, timedelta, timezone as dt_timezone
from urllib import request
from urllib.parse import unquote
from django.utils import timezone
import json
import hashlib
import random
import string
from django.shortcuts import get_object_or_404, redirect, render
from django.core import signing
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django.core.files import File
from django.core.mail import send_mail
from pymongo import MongoClient
from requests import post
from twilio.rest import Client
from bson.errors import InvalidId
from django.conf import settings
from django.db import models
from django.http import Http404, HttpResponseNotAllowed, JsonResponse, FileResponse
from django.db.models import Q
from django.contrib.auth.hashers import check_password, make_password
from .models import ActiveVoiceRecording, BlockList, Group, GroupMessage, GroupReadState, HiddenPersonalChat, LiveRadioParticipant, LiveRadioRoom, LiveRadioSegment, LiveRadioShowLike, LiveRadioVoiceComment, LoginApprovalRequest, MarketOrderUpdate, PasswordChangeHistory, PostLike, PostStar, PostView, Report,MarketOrder,Product,Message, PostComment, PostShare, QA_Answer, QA_Session, Report, SavedChatMessage, SavedPost, SearchHistory, TrackRequest, follower_following, UserPost,UserProfile,Notification,Story,StoryComment,StoryView,VoiceNote, VoiceNoteComment, VoiceNoteLike, MemoryFolder, StoryMemory, ProfileCard
from django.contrib import messages
import re
import os
import mimetypes
import math
import logging


PRIVACY_CHOICES = {'all_over', 'trackers', 'no_one'}
CONTENT_MILESTONES = (100, 1_000, 10_000, 100_000)


def _valid_market_contact_phone(value):
    phone = (value or '').strip()
    return (
        re.fullmatch(r'[0-9+() -]{7,20}', phone)
        and 7 <= sum(character.isdigit() for character in phone) <= 15
    )


def _unread_group_message_count(group, user, read_state_map=None):
    if read_state_map is not None:
        last_read_at = read_state_map.get(str(group.id)) or group.created_at
    else:
        read_state = GroupReadState.objects.filter(group=group, user=user).first()
        last_read_at = read_state.last_read_at if read_state else group.created_at
    blocked_ids = (group.member_blocks or {}).get(user.user_id, [])
    return sum(
        not message.is_system
        and message.sender.user_id != user.user_id
        and message.sender.user_id not in blocked_ids
        and message.timestamp > last_read_at
        for message in GroupMessage.objects.filter(group=group).select_related('sender')
    )


def _create_notification(user_id, message, notification_type, display_id=None, related_id=None, unique=False):
    notification_data = {
        'user_id': user_id,
        'display_id': display_id,
        'sender_id': related_id,
        'notification_type': notification_type,
        'message': message,
        'is_read': False,
    }
    if unique and Notification.objects.filter(
        user_id=user_id,
        sender_id=related_id,
        notification_type=notification_type,
        message=message,
    ).exists():
        return
    Notification.objects.create(**notification_data)


def _content_milestone_recipients(owner, privacy_field):
    is_public = (
        not owner.is_private
        and getattr(owner, privacy_field, 'all_over') == 'all_over'
    )
    if is_public:
        return set(UserProfile.objects.values_list('user_id', flat=True))

    follower_ids = follower_following.objects.filter(
        following_id=owner.user_id,
    ).values_list('follower_id', flat=True)
    return {owner.user_id, *follower_ids}


def _notify_content_milestone(owner, content_id, content_kind, milestone, metric, privacy_field):
    if content_kind == 'post':
        notification_type = 'POST_MILESTONE'
        message = f"@{owner.user_id}'s post reached {milestone:,} {metric}."
    else:
        notification_type = 'STORY_MILESTONE'
        message = f"@{owner.user_id}'s story reached {milestone:,} {metric}."

    for recipient_id in _content_milestone_recipients(owner, privacy_field):
        _create_notification(
            user_id=recipient_id,
            display_id=owner.user_id,
            related_id=str(content_id),
            notification_type=notification_type,
            message=message,
            unique=True,
        )


def _post_milestone_notification(post, milestone, metric):
    _notify_content_milestone(
        post.author,
        post.id,
        'post',
        milestone,
        metric,
        'who_can_read',
    )


def _notify_profile_picture_changed(user):
    follower_ids = follower_following.objects.filter(
        following_id=user.user_id,
    ).values_list('follower_id', flat=True)
    for follower_id in set(follower_ids):
        _create_notification(
            user_id=follower_id,
            display_id=user.user_id,
            related_id=user.user_id,
            notification_type='PROFILE_PICTURE',
            message='changed their profile picture.',
        )


def _post_like_count(post):
    liker_ids = set(post.likes.values_list('user_id', flat=True))
    liker_ids.update(
        PostLike.objects.filter(post=post).values_list('user__user_id', flat=True),
    )
    return len(liker_ids)


def _is_follower(viewer, owner):
    if not viewer or not owner:
        return False
    return follower_following.objects.filter(
        follower_id=viewer.user_id,
        following_id=owner.user_id,
    ).exists()


def _remove_follow_relationships(first_user_id, second_user_id):
    follower_following.objects.filter(
        Q(follower_id=first_user_id, following_id=second_user_id)
        | Q(follower_id=second_user_id, following_id=first_user_id)
    ).delete()
    TrackRequest.objects.filter(
        Q(requester_id=first_user_id, target_id=second_user_id)
        | Q(requester_id=second_user_id, target_id=first_user_id)
    ).delete()


def _pending_track_requests_for(owner_user_id):
    pending_rows = [
        req for req in TrackRequest.objects.filter(target_id=owner_user_id).order_by('-created_at')
        if getattr(req, 'status', 'pending') == 'pending'
    ]
    if not pending_rows:
        return []
    req_ids = [req.requester_id for req in pending_rows]
    profiles = {
        profile.user_id: profile
        for profile in UserProfile.objects.filter(user_id__in=req_ids)
    }
    i_follow_set = set(
        follower_following.objects.filter(
            follower_id=owner_user_id,
            following_id__in=req_ids,
        ).values_list('following_id', flat=True)
    )
    i_requested_set = {
        req.target_id
        for req in TrackRequest.objects.filter(
            requester_id=owner_user_id,
            target_id__in=req_ids,
        )
        if getattr(req, 'status', 'pending') == 'pending'
    }
    enriched = []
    for req in pending_rows:
        prof = profiles.get(req.requester_id)
        enriched.append({
            'requester_id': req.requester_id,
            'profile': prof,
            'i_follow': req.requester_id in i_follow_set,
            'i_requested': req.requester_id in i_requested_set,
            'is_private': bool(getattr(prof, 'is_private', False)) if prof else False,
            'created_at': req.created_at,
        })
    return enriched


def _can_access_owner_setting(viewer, owner, setting_name, cache=None):
    if viewer and viewer.user_id == owner.user_id:
        return True
    setting = getattr(owner, setting_name, 'all_over')
    if setting not in PRIVACY_CHOICES or setting == 'no_one':
        return False
    viewer_id = viewer.user_id if viewer else None
    blocked_key = ('blocked', viewer_id, owner.user_id)
    if cache is not None and blocked_key in cache:
        if cache[blocked_key]:
            return False
    elif viewer:
        is_blocked = (
            owner.blocked_users.filter(pk=viewer.pk).exists()
            or viewer.blocked_users.filter(pk=owner.pk).exists()
        )
        if cache is not None:
            cache[blocked_key] = is_blocked
        if is_blocked:
            return False
    elif cache is not None:
        cache[blocked_key] = False

    if not owner.is_private and setting == 'all_over':
        return True

    follow_key = ('follow', viewer_id, owner.user_id)
    if cache is not None and follow_key in cache:
        cached_val = cache[follow_key]
        is_follower = cached_val[0] if isinstance(cached_val, tuple) else bool(cached_val)
    else:
        is_follower = _is_follower(viewer, owner)
        if cache is not None:
            cache[follow_key] = (is_follower, False)
    if owner.is_private and not is_follower:
        return False
    if setting == 'trackers':
        return is_follower
    return setting == 'all_over'


def _can_message_user(viewer, owner, cache=None):
    if not viewer or not owner or viewer.pk == owner.pk or viewer.user_id == owner.user_id:
        return False
    setting = getattr(owner, 'who_can_message', 'all_over')
    if setting not in PRIVACY_CHOICES or setting == 'no_one':
        return False

    msg_block_key = ('msg_blocked', viewer.user_id, owner.user_id)
    if cache is not None and msg_block_key in cache:
        if cache[msg_block_key]:
            return False
    else:
        is_blocked = (
            owner.blocked_users.filter(pk=viewer.pk).exists()
            or viewer.blocked_users.filter(pk=owner.pk).exists()
            or BlockList.objects.filter(blocker=owner, blocked=viewer).exists()
            or BlockList.objects.filter(blocker=viewer, blocked=owner).exists()
        )
        if cache is not None:
            cache[msg_block_key] = is_blocked
        if is_blocked:
            return False

    if setting == 'all_over':
        return True

    mutual_key = ('mutual_follow', viewer.user_id, owner.user_id)
    if cache is not None and mutual_key in cache:
        return cache[mutual_key]
    owner_follows_viewer = follower_following.objects.filter(
        follower_id=owner.user_id,
        following_id=viewer.user_id,
    ).exists()
    viewer_follows_owner = follower_following.objects.filter(
        follower_id=viewer.user_id,
        following_id=owner.user_id,
    ).exists()
    is_mutual = owner_follows_viewer and viewer_follows_owner
    if cache is not None:
        cache[mutual_key] = is_mutual
    return is_mutual


def _blocked_user_ids_for(user):
    blocked_ids = set()
    if not user or not getattr(user, 'user_id', None):
        return blocked_ids
    try:
        if hasattr(user, 'blocked_users'):
            blocked_ids.update(user.blocked_users.values_list('user_id', flat=True))
    except Exception:
        pass
    try:
        if hasattr(user, 'blocked_by_me'):
            blocked_ids.update(user.blocked_by_me.values_list('user_id', flat=True))
    except Exception:
        pass
    try:
        for row in BlockList.objects.filter(
            Q(blocker=user) | Q(blocked=user)
        ).select_related('blocker', 'blocked'):
            if getattr(row, 'blocker', None) and row.blocker.user_id != user.user_id:
                blocked_ids.add(row.blocker.user_id)
            if getattr(row, 'blocked', None) and row.blocked.user_id != user.user_id:
                blocked_ids.add(row.blocked.user_id)
    except Exception:
        pass
    return blocked_ids


def _get_moon_mates_for_user(me, limit=60, include_public_fallback=False, following_ids=None):
    if not me or not getattr(me, 'user_id', None):
        return []
    u_id = me.user_id
    if following_ids is None:
        following_ids = list(
            follower_following.objects.filter(follower_id=u_id).values_list('following_id', flat=True)
        )
    else:
        following_ids = list(following_ids)

    follower_ids = list(
        follower_following.objects.filter(following_id=u_id).values_list('follower_id', flat=True)
    )
    following_set = set(following_ids)
    follower_set = set(follower_ids)

    dm_partner_ids = []
    try:
        recent_msgs = list(
            Message.objects.filter(Q(sender=me) | Q(receiver=me))
            .select_related('sender', 'receiver')
            .order_by('-timestamp')[:40]
        )
        for msg in recent_msgs:
            other = msg.receiver if getattr(msg, 'sender_id', None) == getattr(me, 'pk', None) else msg.sender
            other_id = getattr(other, 'user_id', None)
            if other_id and other_id != u_id:
                dm_partner_ids.append(other_id)
    except Exception:
        pass

    blocked_ids = _blocked_user_ids_for(me)
    ordered_ids = []
    seen = {u_id} | blocked_ids
    for candidate_id in (*following_ids, *follower_ids, *dm_partner_ids):
        if candidate_id and candidate_id not in seen:
            seen.add(candidate_id)
            ordered_ids.append(candidate_id)
            if len(ordered_ids) >= limit:
                break

    profiles_by_id = {}
    if ordered_ids:
        for prof in UserProfile.objects.filter(user_id__in=ordered_ids):
            profiles_by_id[prof.user_id] = prof

    mates = []
    for candidate_id in ordered_ids:
        prof = profiles_by_id.get(candidate_id)
        if not prof:
            continue
        msg_setting = getattr(prof, 'who_can_message', 'all_over')
        if msg_setting == 'no_one' or msg_setting not in PRIVACY_CHOICES:
            continue
        if msg_setting == 'trackers' and not (candidate_id in following_set and candidate_id in follower_set):
            continue
        if candidate_id in following_set and candidate_id in follower_set:
            prof.mate_relation = 'Moon Mate'
        elif candidate_id in following_set:
            prof.mate_relation = 'Tracking'
        elif candidate_id in follower_set:
            prof.mate_relation = 'Tracker'
        else:
            prof.mate_relation = 'Chat Mate'
        mates.append(prof)

    if include_public_fallback and len(mates) < limit:
        try:
            fallback_qs = UserProfile.objects.exclude(user_id=u_id)[:limit * 2]
            for prof in fallback_qs:
                uid = getattr(prof, 'user_id', None)
                if not uid or uid in seen:
                    continue
                seen.add(uid)
                if getattr(prof, 'who_can_message', 'all_over') != 'all_over':
                    continue
                prof.mate_relation = 'Moon User'
                mates.append(prof)
                if len(mates) >= limit:
                    break
        except Exception:
            pass
    return mates


def _attach_post_interaction_data(posts):
    post_ids = [post.id for post in posts if getattr(post, 'id', None) is not None]
    if not post_ids:
        return
    comments_by_post = {}
    share_counts = {}
    try:
        comments_qs = PostComment.objects.filter(
            post_id__in=post_ids,
        ).select_related('author').order_by('created_at')
        for comment in comments_qs:
            pid = str(comment.post_id)
            comments_by_post.setdefault(pid, []).append(comment)
        for pid in PostShare.objects.filter(post_id__in=post_ids).values_list('post_id', flat=True):
            key = str(pid)
            share_counts[key] = share_counts.get(key, 0) + 1
    except Exception:
        for post in posts:
            post.has_preloaded_meta = False
        return

    for post in posts:
        pid = str(post.id)
        comment_list = comments_by_post.get(pid, [])
        post.has_preloaded_meta = True
        post.preloaded_comments = comment_list
        post.preloaded_comment_preview = comment_list[:3]
        post.preloaded_comment_preview_two = comment_list[:2]
        post.preloaded_comment_count = len(comment_list)
        post.preloaded_share_count = share_counts.get(pid, 0)


def _get_user_groups_for_share(me):
    if not me or not getattr(me, 'user_id', None):
        return []
    try:
        return list(Group.objects.filter(members=me).order_by('-created_at'))
    except Exception:
        return []


def _attach_shared_item_cards(messages, viewer, include_stories=True):
    story_cache = {}
    post_cache = {}
    profile_cache = {}
    voice_cache = {}
    radio_cache = {}
    access_cache = {}
    now_dt = timezone.now()
    story_cutoff = now_dt - timedelta(hours=24)

    for msg in messages:
        if getattr(msg, 'is_system', False):
            continue
        body = (getattr(msg, 'body', None) or '')
        story_match = (
            re.search(r'^moon-story:([a-fA-F0-9]{24})\n(.*)$', body, re.DOTALL)
            if include_stories
            else None
        )
        post_match = re.search(
            r'(?:moon-post:|/show_user_posts/[^/?]+/\?post_id=)([a-fA-F0-9]{24})',
            body,
        )
        voice_match = re.search(r'moon-voice:([a-fA-F0-9]{24})', body)
        radio_match = re.search(r'moon-radio:([a-fA-F0-9]{24})', body)
        profile_match = re.search(
            r'moon-profile:([^/?\s]+)|/tm_profile/([^/?]+)|[?&]u_id=([^&\s]+)',
            body,
        )
        if story_match:
            sid = story_match.group(1)
            msg.story_reply_text = story_match.group(2)
            if sid not in story_cache:
                try:
                    story_cache[sid] = _get_story_or_404(sid)
                except Http404:
                    story_cache[sid] = None
            shared_story = story_cache[sid]
            if (
                shared_story
                and shared_story.created_at > story_cutoff
                and _can_view_story(viewer, shared_story, cache=access_cache)
            ):
                msg.shared_story = shared_story
            else:
                msg.shared_story_unavailable = True
        elif post_match:
            pid = post_match.group(1)
            if pid not in post_cache:
                post_cache[pid] = _get_post_by_id(pid)
            shared_post = post_cache[pid]
            if shared_post and _can_access_owner_setting(
                viewer,
                shared_post.author,
                'who_can_read',
                cache=access_cache,
            ):
                msg.shared_post = shared_post
            else:
                msg.shared_item_unavailable = True
        elif voice_match:
            vid = voice_match.group(1)
            if vid not in voice_cache:
                try:
                    voice_cache[vid] = VoiceNote.objects.select_related('user').filter(pk=ObjectId(vid)).first()
                except Exception:
                    voice_cache[vid] = None
            shared_voice = voice_cache[vid]
            if shared_voice and _can_access_owner_setting(
                viewer,
                shared_voice.user,
                'who_can_read',
                cache=access_cache,
            ):
                msg.shared_voice = shared_voice
            else:
                msg.shared_item_unavailable = True
        elif radio_match:
            rid = radio_match.group(1)
            if rid not in radio_cache:
                try:
                    radio_cache[rid] = LiveRadioRoom.objects.select_related('host').filter(pk=ObjectId(rid)).first()
                except Exception:
                    radio_cache[rid] = None
            shared_radio = radio_cache[rid]
            if (
                shared_radio
                and _can_access_owner_setting(
                    viewer,
                    shared_radio.host,
                    'who_can_radio',
                    cache=access_cache,
                )
                and not _user_is_radio_blocked(shared_radio, viewer)
            ):
                is_live_show = getattr(shared_radio, 'status', '') == LiveRadioRoom.STATUS_LIVE
                msg.shared_radio = {
                    'id': str(shared_radio.id),
                    'title': shared_radio.title,
                    'description': shared_radio.description or '',
                    'host': shared_radio.host,
                    'is_live': is_live_show,
                    'open_url': f'/radio/open/{shared_radio.id}/',
                    'status_label': 'LIVE SHOW ON AIR' if is_live_show else 'RADIO SHOW',
                }
            else:
                msg.shared_item_unavailable = True
        elif profile_match or body.strip().startswith('moon-profile:'):
            stripped_body = body.strip()
            if stripped_body.startswith('moon-profile:'):
                shared_user_id = unquote(stripped_body.split(':', 1)[1].strip())
            else:
                raw_uid = next(
                    (value for value in profile_match.groups() if value),
                    None,
                )
                shared_user_id = unquote(raw_uid).strip() if raw_uid else None
            if shared_user_id not in profile_cache:
                profile_cache[shared_user_id] = (
                    UserProfile.objects.filter(user_id=shared_user_id).first()
                    if shared_user_id
                    else None
                )
            shared_profile = profile_cache[shared_user_id]
            if shared_profile:
                msg.shared_profile = shared_profile
            else:
                msg.shared_item_unavailable = True


def _is_plain_text_chat_message(message):
    body = (message.body or '').strip()
    if not body:
        return False
    if any(
        getattr(getattr(message, field_name, None), 'name', None)
        for field_name in ('post_media', 'audio_file', 'video_note', 'voice_note')
    ):
        return False
    return not (
        body.startswith(('moon-story:', 'moon-post:', 'moon-profile:', 'moon-voice:', 'moon-radio:'))
        or '/show_user_posts/' in body
        or '/tm_profile/' in body
    )


def _can_view_story(viewer, story, cache=None):
    owner = story.author
    if viewer and viewer.user_id == owner.user_id:
        return True
    if not _can_access_owner_setting(viewer, owner, 'who_can_story', cache=cache):
        return False
    if viewer and story.hidden_from.filter(pk=viewer.pk).exists():
        return False
    if story.privacy == 'close':
        viewer_id = viewer.user_id if viewer else None
        close_key = ('close', viewer_id, owner.user_id)
        if cache is not None and close_key in cache:
            return cache[close_key]
        allowed = bool(
            viewer
            and follower_following.objects.filter(
                follower_id=viewer.user_id,
                following_id=owner.user_id,
                is_close_friends=True,
            ).exists()
        )
        if cache is not None:
            cache[close_key] = allowed
        return allowed
    return story.privacy == 'public'


def _get_story_or_404(story_id):
    try:
        story_object_id = ObjectId(str(story_id))
    except (InvalidId, TypeError, ValueError) as error:
        raise Http404('Story not found.') from error
    return get_object_or_404(Story, pk=story_object_id)


def submit_report(request):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'POST required.'}, status=405)
    reporter_id = request.session.get('user_id')
    if not reporter_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'status': 'error', 'message': 'Invalid report request.'}, status=400)

    reported_id = data.get('receiver_id')
    reason = data.get('reason', '').strip()
    if not reported_id or not reason:
        return JsonResponse({'status': 'error', 'message': 'User and report reason are required.'}, status=400)

    try:
        reporter = UserProfile.objects.get(user_id=reporter_id)
        reported = UserProfile.objects.get(user_id=reported_id)
    except UserProfile.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)
    if reporter.pk == reported.pk:
        return JsonResponse({'status': 'error', 'message': 'You cannot report your own account.'}, status=400)

    report = Report.objects.create(
        reporter=reporter,
        reported_user=reported,
        reason=reason[:200],
    )
    return JsonResponse({'status': 'success', 'report_id': str(report.id)})

def report_list_view(request):
    user_id = request.session.get('user_id')
    if not user_id:
        return redirect('tm_enters')
    me = get_object_or_404(UserProfile, user_id=user_id)
    reports = Report.objects.filter(reporter=me).order_by('-created_at')
    return render(request, 'core/TM CHECK_Reprt.html', {'reports': reports})

# 1. Password Hash Function
def hash_password(password):
    """SHA256 hashing for password security."""
    return hashlib.sha256(password.encode('utf-8')).hexdigest()

def _activate_user_session(request, user, persistent=True):
    full_name = f'{user.first_name} {user.last_name}'.strip()
    profile_pic = (
        user.profile_picture.url
        if getattr(user, 'profile_picture', None)
        else '/static/TMimage1/dd.png'
    )
    if request.session.get('user_id') != user.user_id:
        request.session['user_id'] = user.user_id
    if request.session.get('user_full_name') != full_name:
        request.session['user_full_name'] = full_name
    if request.session.get('user_profile_pic') != profile_pic:
        request.session['user_profile_pic'] = profile_pic
    if persistent and not request.session.get('session_persistent'):
        request.session['session_persistent'] = True
        if hasattr(request.session, 'set_expiry'):
            request.session.set_expiry(settings.SESSION_COOKIE_AGE)


def _redirect_if_logged_in(request):
    u_id = request.session.get('user_id')
    if not u_id:
        return None
    user = UserProfile.objects.filter(user_id=u_id).first()
    if user:
        _activate_user_session(request, user, persistent=True)
        return redirect('tm_feed_area')
    if hasattr(request.session, 'flush'):
        request.session.flush()
    else:
        request.session.clear()
    return None


# # 2. Page Rendering Views
def login_signup_page(request):
    if request.GET.get('manual') not in ('1', 'true'):
        redirect_response = _redirect_if_logged_in(request)
        if redirect_response is not None:
            return redirect_response
    response = render(request, 'core/TM loading.html')
    response['Cache-Control'] = 'private, no-store'
    return response

def tm_enters_view(request):
    if request.GET.get('manual') not in ('1', 'true'):
        redirect_response = _redirect_if_logged_in(request)
        if redirect_response is not None:
            return redirect_response
    response = render(request, 'core/TM enters.html')
    response['Cache-Control'] = 'private, no-store'
    return response

def tm_success_area_view(request):
    user_id = request.session.get('user_id', 'Guest')
    context = {'username': user_id}
    return render(request, 'core/TM SuccessfulAera.html', context)

def tm_search_view(request):
    return render(request, 'core/TM search results.html')


def _hidden_chat_pair_key(first_user_id, second_user_id):
    pair = '\0'.join(sorted((first_user_id, second_user_id)))
    return hashlib.sha256(pair.encode('utf-8')).hexdigest()

import json
from django.shortcuts import render, redirect
from django.http import JsonResponse
from django.db.models import Q
from .models import UserProfile, Message, Group, follower_following, HiddenPersonalChat


def _format_relative_time_ago(dt, now=None):
    if not dt:
        return ''
    ref = now or timezone.now()
    if timezone.is_naive(ref):
        ref = timezone.make_aware(ref, timezone.get_current_timezone())
    aware_dt = dt
    if timezone.is_naive(aware_dt):
        aware_dt = timezone.make_aware(aware_dt, timezone.get_current_timezone())
    diff_seconds = max(0, int((ref - aware_dt).total_seconds()))
    if diff_seconds < 45:
        return 'Just now'
    if diff_seconds < 3600:
        return f'{diff_seconds // 60}m ago'
    if diff_seconds < 86400:
        return f'{diff_seconds // 3600}h ago'
    if diff_seconds < 604800:
        return f'{diff_seconds // 86400}d ago'
    if diff_seconds < 2592000:
        return f'{diff_seconds // 604800}w ago'
    return timezone.localtime(aware_dt).strftime('%d %b')


def talk_view(request):
    u_id = request.session.get('user_id')
    if not u_id:
        return redirect('tm_enters')

    me = UserProfile.objects.get(user_id=u_id)
    hidden_chats = list(
        HiddenPersonalChat.objects.filter(
            Q(owner=me) | Q(partner=me)
        ).select_related('owner', 'partner')
    )
    hidden_by_partner = {}
    for hidden_chat in hidden_chats:
        hidden_partner = (
            hidden_chat.partner
            if hidden_chat.owner.user_id == me.user_id
            else hidden_chat.owner
        )
        hidden_by_partner[hidden_partner.user_id] = hidden_chat

    # 1. Personal Chats logic (preloaded sender/receiver avoids N+1 roundtrips)
    all_msgs = list(
        Message.objects.filter(
            Q(sender=me) | Q(receiver=me)
        ).select_related('sender', 'receiver').order_by('-timestamp')
    )
    recent_mates = []
    partner_ids = set()
    unread_by_partner = {}

    for msg in all_msgs:
        partner = msg.receiver if msg.sender_id == me.pk else msg.sender
        if not partner:
            continue
        p_uid = partner.user_id
        hidden_chat = hidden_by_partner.get(p_uid)
        chat_locked = hidden_chat is not None
        if msg.receiver_id == me.pk and not msg.is_read and not chat_locked:
            unread_by_partner[p_uid] = unread_by_partner.get(p_uid, 0) + 1
        if p_uid not in partner_ids:
            partner_ids.add(p_uid)
            recent_mates.append({
                'type': 'personal',
                'profile': partner,
                'first_name': partner.first_name,
                'last_msg': 'Hidden chat · Tap to enter passcode' if chat_locked else (
                    'Shared a voice recording' if (msg.body or '').strip().startswith('moon-voice:')
                    else (
                        'Shared a live radio show' if (msg.body or '').strip().startswith('moon-radio:')
                        else (msg.body[:25] if msg.body else "Media")
                    )
                ),
                'time': msg.timestamp,
                'unread_count': 0,
                'chat_hidden': hidden_chat is not None,
                'chat_locked': chat_locked,
                'can_hide_chat': hidden_chat is None,
            })

    for partner_id, hidden_chat in hidden_by_partner.items():
        if partner_id in partner_ids:
            continue
        partner = (
            hidden_chat.partner
            if hidden_chat.owner.user_id == me.user_id
            else hidden_chat.owner
        )
        chat_locked = True
        partner_ids.add(partner_id)
        recent_mates.append({
            'type': 'personal',
            'profile': partner,
            'first_name': partner.first_name,
            'last_msg': 'Hidden chat · Tap to enter passcode' if chat_locked else 'No messages yet',
            'time': hidden_chat.created_at,
            'unread_count': 0,
            'chat_hidden': True,
            'chat_locked': chat_locked,
            'can_hide_chat': False,
        })

    for mate in recent_mates:
        if mate['type'] == 'personal':
            mate['unread_count'] = unread_by_partner.get(mate['profile'].user_id, 0)

    # 2. Group Chats logic (batched read states + latest message timestamp)
    my_groups = list(Group.objects.filter(members=me).order_by('-created_at'))
    read_states_by_group = {
        str(rs.group_id): rs.last_read_at
        for rs in GroupReadState.objects.filter(user=me)
    } if my_groups else {}
    latest_group_msg_time = {}
    if my_groups:
        try:
            for gm in GroupMessage.objects.filter(group__in=my_groups).order_by('-timestamp'):
                gid = str(getattr(gm, 'group_id', getattr(getattr(gm, 'group', None), 'id', '')))
                if gid and gid not in latest_group_msg_time:
                    latest_group_msg_time[gid] = gm.timestamp
        except Exception:
            pass
    for gp in my_groups:
        gp_time = latest_group_msg_time.get(str(gp.id)) or gp.created_at
        recent_mates.append({
            'type': 'group',
            'profile': gp,
            'first_name': gp.name,
            'last_msg': "Group Chat",
            'time': gp_time,
            'unread_count': _unread_group_message_count(gp, me, read_state_map=read_states_by_group),
        })

    now_dt = timezone.now()
    if timezone.is_naive(now_dt):
        now_dt = timezone.make_aware(now_dt, timezone.get_current_timezone())

    def _safe_sort_ts(item):
        ts = item.get('time') or now_dt
        if timezone.is_naive(ts):
            return timezone.make_aware(ts, timezone.get_current_timezone())
        return ts

    recent_mates.sort(key=_safe_sort_ts, reverse=True)
    for mate in recent_mates:
        ts = _safe_sort_ts(mate) if mate.get('time') else None
        mate['time_ago'] = _format_relative_time_ago(ts, now_dt) if ts else ''
        mate['time_iso'] = ts.isoformat() if ts else ''

    # 3. Single UserProfile fetch split into Following + Other Users in memory
    i_follow_ids = list(
        follower_following.objects.filter(follower_id=u_id).values_list('following_id', flat=True)
    )
    i_follow_set = set(i_follow_ids)
    follow_order = {uid: idx for idx, uid in enumerate(i_follow_ids)}

    all_other_users = list(UserProfile.objects.exclude(user_id=u_id))
    following_mates = [user for user in all_other_users if user.user_id in i_follow_set]
    following_mates.sort(key=lambda user: follow_order.get(user.user_id, 999999))
    other_mates = [user for user in all_other_users if user.user_id not in i_follow_set]

    group_following_mates = following_mates
    group_other_mates = other_mates
    group_mates = group_following_mates + group_other_mates
    chat_mates = following_mates + other_mates

    response = render(request, 'core/TM talk room.html', {
        'recent_mates': recent_mates,
        'following_mates': following_mates,
        'other_mates': other_mates,
        'group_following_mates': group_following_mates,
        'group_other_mates': group_other_mates,
        'chat_mates': chat_mates,
        'group_mates': group_mates,
        'my_id': me.user_id
    })
    response['Cache-Control'] = 'private, no-store'
    return response
# 🟢 Chat Action Handlers
def chat_actions(request, u_id):
    me = UserProfile.objects.get(user_id=request.session['user_id'])
    target = UserProfile.objects.get(user_id=u_id)
    action = request.GET.get('action')
    val = request.GET.get('val')

    if action == 'delete':
        Message.objects.filter(Q(sender=me, receiver=target) | Q(sender=target, receiver=me)).delete()
    elif action == 'limit':
        target.msg_limit = int(val)
        target.save()
    elif action == 'nick':
        target.nickname = val
        target.save()
    
    return JsonResponse({'status': 'success'})


@require_POST
def hide_personal_chat(request, partner_id):
    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
    owner = UserProfile.objects.filter(user_id=user_id).first()
    partner = UserProfile.objects.filter(user_id=partner_id).first()
    if not owner or not partner:
        return JsonResponse({'status': 'error', 'message': 'Chat user not found.'}, status=404)
    if owner.user_id == partner.user_id:
        return JsonResponse({'status': 'error', 'message': 'You cannot hide a chat with yourself.'}, status=400)
    if not Message.objects.filter(
        Q(sender=owner, receiver=partner) | Q(sender=partner, receiver=owner),
    ).exists():
        return JsonResponse(
            {'status': 'error', 'message': 'Only an existing personal chat can be hidden.'},
            status=404,
        )

    code = request.POST.get('hide_code', '').strip()
    if len(code) < 6 or len(code) > 64:
        return JsonResponse(
            {'status': 'error', 'message': 'Choose a passcode between 6 and 64 characters.'},
            status=400,
        )

    pair_key = _hidden_chat_pair_key(owner.user_id, partner.user_id)
    if HiddenPersonalChat.objects.filter(pair_key=pair_key).exists():
        return JsonResponse(
            {'status': 'error', 'message': 'This chat is already hidden by one of its participants.'},
            status=409,
        )
    HiddenPersonalChat.objects.create(
        owner=owner,
        partner=partner,
        pair_key=pair_key,
        code_hash=make_password(code),
    )
    return JsonResponse({'status': 'success'})


@require_POST
def unhide_personal_chat(request, partner_id):
    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
    owner = UserProfile.objects.filter(user_id=user_id).first()
    partner = UserProfile.objects.filter(user_id=partner_id).first()
    if not owner or not partner:
        return JsonResponse({'status': 'error', 'message': 'Chat user not found.'}, status=404)

    hidden_chat = HiddenPersonalChat.objects.filter(
        pair_key=_hidden_chat_pair_key(owner.user_id, partner.user_id),
    ).first()
    if not hidden_chat:
        return JsonResponse({'status': 'error', 'message': 'This chat is not hidden.'}, status=404)
    if hidden_chat.owner.user_id != owner.user_id:
        return JsonResponse(
            {'status': 'error', 'message': 'Only the person who hid this chat can unhide it.'},
            status=403,
        )
    hidden_chat.delete()
    return JsonResponse({'status': 'success'})


# In dono views ko check karlo, baaki sab as it is rahega
from django.shortcuts import render, redirect
from django.db.models import Q
from .models import UserProfile, BlockList, Message

def personal_chat(request, receiver_id):
    u_id = request.session.get('user_id')
    if not u_id: 
        return redirect('tm_enters')
    
    me = UserProfile.objects.filter(user_id=u_id).first()
    if not me:
        return redirect('tm_enters')
    partner = UserProfile.objects.filter(user_id=receiver_id).first()
    if not partner:
        return redirect('chat_mate')
    hidden_pair_key = _hidden_chat_pair_key(me.user_id, partner.user_id)
    hidden_chat = HiddenPersonalChat.objects.filter(pair_key=hidden_pair_key).first()
    if hidden_chat:
        access_key = f'hidden_chat_access_{hidden_pair_key}'
        render_key = f'hidden_chat_render_once_{hidden_pair_key}'
        can_render_chat = False
        if request.method == 'GET' and request.session.pop(render_key, False):
            request.session.modified = True
            can_render_chat = bool(request.session.get(access_key))
        elif (
            request.method == 'POST'
            and 'hide_code' not in request.POST
            and request.session.get(access_key)
        ):
            can_render_chat = True

        if not can_render_chat:
            error_message = None
            if request.method == 'POST' and 'hide_code' in request.POST:
                now = int(timezone.now().timestamp())
                attempt_key = f'hidden_chat_attempts_{hidden_pair_key}'
                attempt_state = request.session.get(attempt_key, {})
                blocked_until = attempt_state.get('blocked_until', 0)
                if blocked_until > now:
                    error_message = 'Too many incorrect codes. Try again in a few minutes.'
                elif check_password(request.POST.get('hide_code', ''), hidden_chat.code_hash):
                    request.session[access_key] = True
                    request.session[render_key] = True
                    request.session.pop(attempt_key, None)
                    request.session.modified = True
                    return redirect('personal_chat', receiver_id=receiver_id)
                else:
                    recent_attempts = [
                        attempt
                        for attempt in attempt_state.get('attempts', [])
                        if now - attempt < 300
                    ]
                    recent_attempts.append(now)
                    attempt_state = {'attempts': recent_attempts}
                    if len(recent_attempts) >= 5:
                        attempt_state['blocked_until'] = now + 300
                        error_message = 'Too many incorrect codes. Try again in a few minutes.'
                    else:
                        error_message = 'Incorrect code. Please try again.'
                    request.session[attempt_key] = attempt_state
                    request.session.modified = True
            return render(request, 'core/TM hidden chat lock.html', {
                'partner': partner,
                'error_message': error_message,
            })
    
    # Batched block check
    block_rows = list(
        BlockList.objects.filter(
            Q(blocker=me, blocked=partner) | Q(blocker=partner, blocked=me)
        ).select_related('blocker', 'blocked')
    )
    i_have_blocked = any(getattr(b, 'blocker_id', None) == me.pk for b in block_rows)
    they_have_blocked = any(getattr(b, 'blocker_id', None) == partner.pk for b in block_rows)
    m2m_blocked = (
        me.pk != partner.pk
        and (
            partner.blocked_users.filter(pk=me.pk).exists()
            or me.blocked_users.filter(pk=partner.pk).exists()
        )
    )
    is_blocked = i_have_blocked or they_have_blocked or m2m_blocked

    if is_blocked or me.pk == partner.pk:
        can_message = False
    else:
        setting = getattr(partner, 'who_can_message', 'all_over')
        if setting not in PRIVACY_CHOICES or setting == 'no_one':
            can_message = False
        elif setting == 'all_over':
            can_message = True
        else:
            can_message = (
                follower_following.objects.filter(
                    follower_id=partner.user_id,
                    following_id=me.user_id,
                ).exists()
                and follower_following.objects.filter(
                    follower_id=me.user_id,
                    following_id=partner.user_id,
                ).exists()
            )

    if request.method == "POST":
        if is_blocked or not can_message:
            return JsonResponse(
                {'status': 'error', 'message': 'Messaging unavailable by this user.'},
                status=403,
            )

        msg_body = request.POST.get('message', '').strip()
        chat_media = request.FILES.get('chat_media') 
        
        if msg_body or chat_media:
            new_msg = Message.objects.create(sender=me, receiver=partner, body=msg_body)
            if chat_media:
                new_msg.post_media = chat_media
                new_msg.save()
            if hidden_chat:
                request.session[f'hidden_chat_render_once_{hidden_pair_key}'] = True
                request.session.modified = True
            return redirect(f'/personal_chat/{receiver_id}/')

    messages = list(
        Message.objects.filter(
            Q(sender=me, receiver=partner) | Q(sender=partner, receiver=me)
        ).select_related('sender', 'receiver').order_by('timestamp')
    )
    if any(
        getattr(msg, 'sender_id', None) == partner.pk
        and (not getattr(msg, 'is_read', False) or not getattr(msg, 'is_seen', False))
        for msg in messages
    ):
        Message.objects.filter(
            sender=partner,
            receiver=me,
        ).update(is_read=True, is_seen=True)

    saved_message_ids = {
        str(message_id)
        for message_id in SavedChatMessage.objects.filter(user=me).values_list(
            'message_id',
            flat=True,
        )
    }

    for msg in messages:
        msg.is_plain_text = _is_plain_text_chat_message(msg)
        msg.is_saved_by_me = str(msg.id) in saved_message_ids
    _attach_shared_item_cards(messages, me, include_stories=True)
    
    # Pinned messages ke liye simple filter (Djongo ke liye safe approach)
    pinned_messages = [msg for msg in messages if getattr(msg, 'is_pinned', False)]

    # Batched forward recipients lookup (avoids O(N * 8) Atlas round-trips)
    recent_chat_msgs = list(
        Message.objects.filter(
            Q(sender=me) | Q(receiver=me)
        ).select_related('sender', 'receiver').order_by('-timestamp')[:150]
    )
    candidate_recipients = []
    seen_recipient_ids = {partner.user_id, me.user_id}
    for existing_message in recent_chat_msgs:
        recipient = (
            existing_message.receiver
            if existing_message.sender_id == me.pk
            else existing_message.sender
        )
        if recipient and recipient.user_id not in seen_recipient_ids:
            seen_recipient_ids.add(recipient.user_id)
            candidate_recipients.append(recipient)

    forward_recipients = []
    if candidate_recipients:
        blocked_uids = set(me.blocked_users.values_list('user_id', flat=True))
        blocked_uids.update(me.blocked_by_me.values_list('user_id', flat=True))
        for b in BlockList.objects.filter(Q(blocker=me) | Q(blocked=me)).select_related('blocker', 'blocked'):
            if getattr(b, 'blocker_id', None) == me.pk and b.blocked:
                blocked_uids.add(b.blocked.user_id)
            elif b.blocker:
                blocked_uids.add(b.blocker.user_id)
        my_following_uids = set(
            follower_following.objects.filter(follower_id=me.user_id).values_list('following_id', flat=True)
        )
        my_follower_uids = set(
            follower_following.objects.filter(following_id=me.user_id).values_list('follower_id', flat=True)
        )
        for recipient in candidate_recipients:
            ruid = recipient.user_id
            if ruid in blocked_uids:
                continue
            r_setting = getattr(recipient, 'who_can_message', 'all_over')
            if r_setting == 'all_over':
                forward_recipients.append(recipient)
            elif r_setting == 'trackers' and ruid in my_following_uids and ruid in my_follower_uids:
                forward_recipients.append(recipient)

    response = render(request, 'core/TM personal_chat.html', {
        'receiver': partner, 
        'messages': messages, 
        'pinned_messages': pinned_messages,
        'forward_recipients': forward_recipients,
        'me': me,
        'is_blocked': is_blocked,
        'i_have_blocked': i_have_blocked,
        'can_message': can_message,
        'hidden_chat': hidden_chat,
    })
    response['Cache-Control'] = 'no-store, private' if hidden_chat else 'private, no-store'
    return response


def personal_chat_seen_status(request, receiver_id):
    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
    if request.method != 'GET':
        return JsonResponse({'status': 'error', 'message': 'GET required.'}, status=405)

    me = UserProfile.objects.filter(user_id=user_id).first()
    partner = UserProfile.objects.filter(user_id=receiver_id).first()
    if not me or not partner:
        return JsonResponse({'status': 'error', 'message': 'Chat user not found.'}, status=404)

    seen_message_ids = [
        str(message_id)
        for message_id, is_seen in Message.objects.filter(
            sender=me,
            receiver=partner,
        ).values_list('id', 'is_seen')
        if is_seen
    ]
    conversation_msgs = list(
        Message.objects.filter(
            Q(sender=me, receiver=partner) | Q(sender=partner, receiver=me)
        ).order_by('timestamp')
    )
    latest_message_id = str(conversation_msgs[-1].id) if conversation_msgs else ''
    response = JsonResponse({
        'status': 'success',
        'seen_message_ids': seen_message_ids,
        'message_count': len(conversation_msgs),
        'latest_message_id': latest_message_id,
    })
    response['Cache-Control'] = 'private, no-store'
    return response

from django.http import JsonResponse
from .models import Message, UserProfile
def upload_voice(request):
    
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'POST required.'}, status=405)

    u_id = request.session.get('user_id')
    if not u_id:
        return JsonResponse({'status': 'error', 'message': 'Login again to send a voice note.'}, status=401)

    voice_file = request.FILES.get('voice_note')
    receiver_id = request.POST.get('receiver_id')
    if not voice_file or not receiver_id:
        return JsonResponse({'status': 'error', 'message': 'Voice recording or receiver is missing.'}, status=400)

    try:
        sender = UserProfile.objects.get(user_id=u_id)
        receiver = UserProfile.objects.get(user_id=receiver_id)
        if not _can_message_user(sender, receiver):
            return JsonResponse({'status': 'error', 'message': 'Messaging is unavailable by this user.'}, status=403)
        blocked = BlockList.objects.filter(blocker=sender, blocked=receiver).exists() or BlockList.objects.filter(blocker=receiver, blocked=sender).exists()
        if blocked:
            return JsonResponse({'status': 'error', 'message': 'Voice notes are unavailable in this chat.'}, status=403)

        Message.objects.create(
            sender=sender,
            receiver=receiver,
            voice_note=voice_file,
            body='Voice Note',
        )
        return JsonResponse({'status': 'success'})
    except UserProfile.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Chat user was not found.'}, status=404)
    except Exception as error:
        return JsonResponse({'status': 'error', 'message': str(error)}, status=500)

import os
from django.conf import settings
from django.http import JsonResponse

# Rename karke 'get_media_assets' kar do taaki confusion na ho
def get_media_assets(request):
    media_type = request.GET.get('type', 'gif') 
    folder_path = os.path.join(settings.BASE_DIR, 'static', 'stickers', media_type)
    
    valid_extensions = ('.gif', '.png', '.jpg', '.jpeg', '.webp') # .webp bhi add kar diya
    try:
        files = [f for f in os.listdir(folder_path) if f.lower().endswith(valid_extensions)]
        return JsonResponse({'assets': files})
    except FileNotFoundError:
        return JsonResponse({'assets': []})
    
def upload_media(request):
    if request.method == 'POST':
        media = request.FILES.get('post_media')
        receiver_id = request.POST.get('receiver_id') # Yahan se id aayegi
        
        # Session se 'me' nikalna
        u_id = request.session.get('user_id')
        me = UserProfile.objects.get(user_id=u_id)
        
        # Receiver dhoondhna
        partner = UserProfile.objects.get(user_id=receiver_id)
        if not _can_message_user(me, partner):
            return JsonResponse({'status': 'error', 'message': 'Messaging is unavailable by this user.'}, status=403)
        
        if media:
            Message.objects.create(sender=me, receiver=partner, post_media=media)
            return JsonResponse({'status': 'success'})
            
    return JsonResponse({'status': 'error'})

# --- 2. Settings View ---
def personal_chat_setting_view(request, receiver_id):
    u_id = request.session.get('user_id')
    if not u_id:
        return redirect('tm_enters')
    me = UserProfile.objects.get(user_id=u_id)
    partner = UserProfile.objects.get(user_id=receiver_id)
    is_blocked = (
        BlockList.objects.filter(blocker=me, blocked=partner).exists()
        or BlockList.objects.filter(blocker=partner, blocked=me).exists()
    )
    saved_messages_sent = SavedChatMessage.objects.filter(
        user=me,
        message__sender=me,
        message__receiver=partner,
    ).select_related('message').order_by('-created_at')
    saved_messages_received = SavedChatMessage.objects.filter(
        user=me,
        message__sender=partner,
        message__receiver=me,
    ).select_related('message').order_by('-created_at')
    
    return render(request, 'core/TM persoanl chat setting.html', {
        'receiver': partner,
        'is_blocked': is_blocked,
        'saved_messages_sent': saved_messages_sent,
        'saved_messages_received': saved_messages_received,
    })

# --- 3. AJAX Actions (Block & Report) ---
def toggle_block(request):
    data = json.loads(request.body)
    me = UserProfile.objects.get(user_id=request.session.get('user_id'))
    partner = UserProfile.objects.get(user_id=data.get('receiver_id'))
    
    block_q = BlockList.objects.filter(blocker=me, blocked=partner)
    if block_q.exists():
        block_q.delete()
        return JsonResponse({'status': 'unblocked'})
    BlockList.objects.create(blocker=me, blocked=partner)
    _remove_follow_relationships(me.user_id, partner.user_id)
    return JsonResponse({'status': 'blocked'})


# 1. AI Wallpaper Search (Unsplash API use karke)
import random
from django.http import JsonResponse

def ai_wallpaper_search(request):
    query = request.GET.get('q', 'moon')
    # AI Search Results
    results = [f"https://picsum.photos/seed/{query}{random.randint(1,999)}/1080/1920" for _ in range(6)]
    
    # 30 Default Images (Sample links)
    defaults = [f"https://picsum.photos/id/{i+10}/1080/1920" for i in range(30)]
    
    # 10 Video Wallpapers (Pexels ya Sample Mp4 links)
    videos = [
        "https://assets.mixkit.co/videos/preview/mixkit-starry-night-sky-over-a-dark-forest-animated-4330-large.mp4",
        "https://assets.mixkit.co/videos/preview/mixkit-slow-motion-of-falling-snow-in-a-forest-at-night-4286-large.mp4",
        "https://assets.mixkit.co/videos/preview/mixkit-abstract-neon-light-strips-flashing-on-a-black-background-40762-large.mp4",
        # ... aise hi 10 links add kar lo
    ]
    
    return JsonResponse({
        'status': 'success', 
        'results': results,
        'defaults': defaults,
        'videos': videos
    })
# 2. Vanish Mode Logic (Seen messages delete karna)
def trigger_vanish_mode(request, receiver_id):
    u_id = request.session.get('user_id')
    # Dono users ke beech ke saare SEEN messages database se permanentaly delete
    deleted_count = Message.objects.filter(
        Q(sender__user_id=u_id, receiver__user_id=receiver_id) | 
        Q(sender__user_id=receiver_id, receiver__user_id=u_id),
        is_read=True
    ).delete()
    return JsonResponse({'status': 'success', 'deleted': deleted_count[0]})
# 3. Chat Search Logic
def search_chat_messages(request, receiver_id):
    query = request.GET.get('q', '')
    u_id = request.session.get('user_id')
    results = Message.objects.filter(
        (Q(sender__user_id=u_id, receiver__user_id=receiver_id) | 
         Q(sender__user_id=receiver_id, receiver__user_id=u_id)),
        body__icontains=query
    ).values('body', 'timestamp')
    return JsonResponse({'results': list(results)})

# 🟢 2. Privacy Page par 2FA Enable/Disable Handle karna (AJAX)
def update_privacy_settings(request):
    if request.method == 'POST' and request.is_ajax():
        u_id = request.session.get('user_id')
        user = UserProfile.objects.get(user_id=u_id)
        
        tfa_status = request.POST.get('tfa') # 'on' ya 'off'
        
        if tfa_status == 'on':
            # UserProfile ke existing security_question field se check karo
            if not user.security_question:
                # Agar setup nahi hai, toh redirect signal bhej do
                return JsonResponse({
                    'status': 'success',
                    'redirect': '/two_factor_setup/?mode=setup'
                })
            # 2FA auto enable MAT karno - user ko manually enable karna hoga
        else:
            user.two_factor_auth = False
            
        user.save()
        return JsonResponse({'status': 'success', 'message': 'Guard Status Updated!'})

from django.shortcuts import render, redirect
from django.utils import timezone
from datetime import timedelta
from django.db.models import Q
from .models import UserProfile, follower_following, Story, UserPost, PostLike

def _attach_post_star_state(posts, user):
    post_ids = [post.id for post in posts]
    stars_by_post = {}
    if user and post_ids:
        stars_by_post = {
            str(post_id): stars_given
            for post_id, stars_given in PostStar.objects.filter(
                post_id__in=post_ids,
                user=user,
            ).values_list('post_id', 'stars_given')
        }
    for post in posts:
        post.user_given_stars = stars_by_post.get(str(post.id), 0)
        post.star_values = range(1, 6)


def _get_post_by_id(post_id):
    try:
        object_id = ObjectId(str(post_id))
    except (InvalidId, TypeError, ValueError):
        return None
    return UserPost.objects.select_related('author').filter(pk=object_id).first()


def _shuffle_feed_posts(posts, request, user_id):
    random.shuffle(posts)
    if len(posts) > 1:
        previous_ids = request.session.get('feed_post_order')
        current_ids = [str(post.id) for post in posts]
        if current_ids == previous_ids:
            posts.append(posts.pop(0))
            current_ids = [str(post.id) for post in posts]
        request.session['feed_post_order'] = current_ids
        request.session['feed_post_order_user'] = user_id
    else:
        if 'feed_post_order' in request.session:
            request.session.pop('feed_post_order', None)
        if 'feed_post_order_user' in request.session:
            request.session.pop('feed_post_order_user', None)
    return posts


def _shuffle_revisited_items(items, request, session_key, user_id):
    random.shuffle(items)
    if len(items) > 1:
        current_ids = [str(item.id) for item in items]
        previous_ids = request.session.get(session_key)
        if current_ids == previous_ids:
            items.append(items.pop(0))
            current_ids = [str(item.id) for item in items]
        request.session[session_key] = current_ids
        request.session[f'{session_key}_user'] = user_id
    else:
        request.session.pop(session_key, None)
        request.session.pop(f'{session_key}_user', None)
    return items


def tm_feed_area_view(request):
    # 1. Session check: User login hai ya nahi
    u_id = request.session.get('user_id')
    if not u_id: 
        return redirect('tm_enters')
    
    try:
        # 2. User ka data fetch karein
        user_data = UserProfile.objects.filter(user_id=u_id).first()
        if not user_data:
            if hasattr(request.session, 'flush'):
                request.session.flush()
            else:
                request.session.clear()
            return redirect('tm_enters')
        _activate_user_session(request, user_data, persistent=True)
        time_threshold = timezone.now() - timedelta(hours=24)

        # 3. Tracking IDs (Doston ki IDs jinhe aap follow karte hain)
        tracking_ids = list(
            follower_following.objects.filter(
                follower_id=u_id
            ).values_list('following_id', flat=True)
        )

        # 🟢 4. SHARE LIST & FRIENDS STORIES (Single batched pass)
        access_cache = {}
        my_friends = _get_moon_mates_for_user(
            user_data,
            limit=60,
            include_public_fallback=False,
            following_ids=tracking_ids,
        )
        if tracking_ids:
            following_profiles = list(UserProfile.objects.filter(user_id__in=tracking_ids))
            friend_map = {friend.user_id: friend for friend in following_profiles}
            friend_stories = Story.objects.filter(
                author__user_id__in=tracking_ids,
                created_at__gt=time_threshold,
            ).select_related('author').order_by('created_at')
            stories_by_owner = {}
            for story in friend_stories:
                if _can_view_story(user_data, story, cache=access_cache):
                    stories_by_owner.setdefault(story.author.user_id, []).append(story)
            following_with_stories = []
            for friend_id, visible_list in stories_by_owner.items():
                story_owner = friend_map.get(friend_id) or visible_list[0].author
                story_owner.visible_stories = visible_list
                following_with_stories.append(story_owner)

            posts_qs = UserPost.objects.filter(
                Q(author__user_id__in=tracking_ids) | Q(author=user_data)
            ).select_related('author').order_by('-created_at')
        else:
            following_with_stories = []
            posts_qs = UserPost.objects.filter(
                author=user_data
            ).select_related('author').order_by('-created_at')

        # 5. Meri Stories
        my_stories = list(
            Story.objects.filter(
                author=user_data,
                created_at__gt=time_threshold,
            ).order_by('created_at')
        )

        # 6. Feed Posts (Meri posts + mere doston ki posts)
        posts = [
            post for post in posts_qs
            if _can_access_owner_setting(user_data, post.author, 'who_can_read', cache=access_cache)
        ]
        if request.session.get('feed_post_order_user') != u_id and 'feed_post_order' in request.session:
            request.session.pop('feed_post_order', None)
        posts = _shuffle_feed_posts(posts, request, u_id)
        if posts:
            _attach_post_star_state(posts, user_data)
            _attach_post_interaction_data(posts)
            for post in posts:
                post.can_view_likes = _can_access_owner_setting(
                    user_data,
                    post.author,
                    'who_can_see_like',
                    cache=access_cache,
                )
                post.can_comment = _can_access_owner_setting(
                    user_data,
                    post.author,
                    'who_can_comment',
                    cache=access_cache,
                )
                post.can_like = _can_access_owner_setting(
                    user_data,
                    post.author,
                    'who_can_like',
                    cache=access_cache,
                )
                post.can_share = _can_access_owner_setting(
                    user_data,
                    post.author,
                    'who_can_share',
                    cache=access_cache,
                )
            user_saved_post_ids = set(
                SavedPost.objects.filter(user=user_data).values_list('post_id', flat=True)
            )
            user_liked_post_ids = list(
                PostLike.objects.filter(user=user_data).values_list('post_id', flat=True)
            )
        else:
            user_saved_post_ids = set()
            user_liked_post_ids = []

        # 9. Sabhi Data ko Template par bhejien
        unread_notifications = sum(
            1
            for is_read in Notification.objects.filter(user_id=u_id).values_list('is_read', flat=True)
            if not is_read
        )
        unread_dm = sum(
            1
            for is_read in Message.objects.filter(receiver=user_data).values_list('is_read', flat=True)
            if not is_read
        )
        user_groups = list(Group.objects.filter(members=user_data))
        if user_groups:
            read_states_by_group = {
                str(rs.group_id): rs.last_read_at
                for rs in GroupReadState.objects.filter(user=user_data)
            }
            unread_group = sum(
                _unread_group_message_count(group, user_data, read_state_map=read_states_by_group)
                for group in user_groups
            )
        else:
            unread_group = 0

        response = render(request, 'core/TM feed.html', {
            'user': user_data,
            'user_stories': my_stories,
            'following_with_stories': following_with_stories,
            'upload_post': posts,
            'saved_post_ids': user_saved_post_ids,
            'user_liked_post_ids': user_liked_post_ids,
            'my_friends': my_friends, # 👈 Ab share sheet mein IDs dikhengi
            'my_groups': sorted(
                user_groups,
                key=lambda g: getattr(g, 'created_at', timezone.now()),
                reverse=True,
            ),
            'chat_is_protected': (
                (getattr(user_data, 'chat_lock_type', None) or 'unlocked') in {'pin', 'pattern'}
                and bool(getattr(user_data, 'chat_lock_value', ''))
            ),
            'unread_count': unread_notifications,
            'unread_message_count': unread_dm + unread_group,
        })
        response['Cache-Control'] = 'private, no-store'
        return response
        
    except Exception as e:
        print(f"🔥 Feed View Error: {e}")
        return render(request, 'core/TM feed.html', {'error': str(e)})

@csrf_exempt
def give_star_view(request):
    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            post_id = data.get('post_id')
            post = _get_post_by_id(post_id)

            if not post:
                return JsonResponse({'status': 'error', 'message': f'Post with ID {post_id} not found in DB.'}, status=404)

            user_id = request.session.get('user_id')
            if not user_id:
                return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
            user_profile = UserProfile.objects.filter(user_id=user_id).first()
            if not user_profile:
                return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)
            if not post.allow_stars:
                return JsonResponse({'status': 'error', 'message': 'Stars are disabled for this post.'}, status=403)
            access_cache = {}
            if not _can_access_owner_setting(user_profile, post.author, 'who_can_read', cache=access_cache):
                return JsonResponse({'status': 'error', 'message': 'You cannot access this post.'}, status=403)
            star_obj, created = PostStar.objects.get_or_create(post=post, user=user_profile)

            if star_obj.stars_given >= 5:
                return JsonResponse({
                    'status': 'limit_reached', 
                    'message': 'Aap already maximum 5 stars de chuke hain!', 
                    'user_stars': 5, 
                    'total_stars': getattr(post, 'total_stars', 0)
                })

            star_obj.stars_given += 1
            star_obj.save()

            post.total_stars = getattr(post, 'total_stars', 0) + 1
            post.save()
            if user_profile.user_id != post.author.user_id:
                _create_notification(
                    user_id=post.author.user_id,
                    display_id=user_profile.user_id,
                    related_id=str(post.id),
                    notification_type='POST_STAR',
                    message=f'gave you {star_obj.stars_given} star{"s" if star_obj.stars_given != 1 else ""} on your post.',
                )

            return JsonResponse({
                'status': 'success',
                'user_stars': star_obj.stars_given,
                'total_stars': post.total_stars
            })
        except Exception as e:
            return JsonResponse({'status': 'error', 'message': str(e)}, status=400)

    return JsonResponse({'status': 'error', 'message': 'Invalid request method'}, status=405)


def post_star_details(request, post_id):
    if request.method != 'GET':
        return JsonResponse({'status': 'error', 'message': 'Invalid request method.'}, status=405)

    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)

    post = _get_post_by_id(post_id)
    if not post:
        return JsonResponse({'status': 'error', 'message': 'Post not found.'}, status=404)
    if not post.allow_stars:
        return JsonResponse({'status': 'error', 'message': 'Stars are disabled for this post.'}, status=404)

    viewer = UserProfile.objects.filter(user_id=user_id).first()
    if not viewer or not _can_access_owner_setting(viewer, post.author, 'who_can_read'):
        return JsonResponse({'status': 'error', 'message': 'You cannot access this post.'}, status=403)

    star_givers = [
        {'user_id': star.user.user_id, 'stars_given': star.stars_given}
        for star in PostStar.objects.filter(
            post=post,
            stars_given__gt=0,
        ).select_related('user').order_by('-stars_given', 'user__user_id')
    ]
    return JsonResponse({
        'status': 'success',
        'total_stars': post.total_stars,
        'star_givers': star_givers,
    })
    

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from bson import ObjectId
import json
from .models import UserProfile, UserPost, PostComment

@csrf_exempt
def add_comment_view(request):
    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            post_id = data.get('post_id')
            comment_text = (data.get('text') or '').strip()
            u_id = request.session.get('user_id')

            if not u_id:
                return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
            if not post_id or not comment_text:
                return JsonResponse({'status': 'error', 'message': 'Missing required fields!'}, status=400)

            user = UserProfile.objects.get(user_id=u_id)
            post = _get_post_by_id(post_id)
            if not post:
                return JsonResponse({'status': 'error', 'message': 'Post not found.'}, status=404)

            access_cache = {}
            if not _can_access_owner_setting(
                user,
                post.author,
                'who_can_read',
                cache=access_cache,
            ):
                return JsonResponse(
                    {'status': 'error', 'message': 'You cannot view this post.'},
                    status=403,
                )
            if not _can_access_owner_setting(
                user,
                post.author,
                'who_can_comment',
                cache=access_cache,
            ):
                return JsonResponse(
                    {'status': 'error', 'message': 'Comments are disabled for this post.'},
                    status=403,
                )
            
            # Create comment
            new_comment = PostComment.objects.create(post=post, author=user, text=comment_text)
            if post.author.user_id != user.user_id:
                _create_notification(
                    user_id=post.author.user_id,
                    display_id=user.user_id,
                    related_id=str(post.id),
                    notification_type='POST_COMMENT',
                    message=f'commented on your post: "{comment_text[:100]}"',
                )
            
            return JsonResponse({
                'status': 'success',
                'user_id': user.user_id,
                'text': new_comment.text
            })
            
        except UserPost.DoesNotExist:
            return JsonResponse({'status': 'error', 'message': 'Post not found.'}, status=404)
        except UserProfile.DoesNotExist:
            return JsonResponse({'status': 'error', 'message': 'User profile not found.'}, status=404)
        except Exception as e:
            print("ERROR IN ADD COMMENT:", str(e))
            return JsonResponse({'status': 'error', 'message': str(e)}, status=500)
            
    return JsonResponse({'status': 'error', 'message': 'Invalid method'}, status=405)




import json
from bson import ObjectId
from django.http import JsonResponse
from .models import UserProfile, UserPost, PostShare, Message

@csrf_exempt
def share_post_direct(request):
    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            post_id = data.get('post_id')
            receiver_id = (data.get('receiver_id') or '').strip()
            group_id = str(data.get('group_id') or '').strip()
            note = (data.get('note') or '').strip()[:500]
            u_id = request.session.get('user_id')

            if not u_id:
                return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
            if not post_id or (not receiver_id and not group_id):
                return JsonResponse({'status': 'error', 'message': 'Missing required fields!'}, status=400)

            sender = UserProfile.objects.filter(user_id=u_id).first()
            if not sender:
                return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)

            access_cache = {}
            post = _get_post_by_id(post_id)
            if not post:
                return JsonResponse({'status': 'error', 'message': 'Post not found.'}, status=404)
            if not _can_access_owner_setting(
                sender,
                post.author,
                'who_can_share',
                cache=access_cache,
            ):
                return JsonResponse(
                    {'status': 'error', 'message': 'Sharing is disabled for this post.'},
                    status=403,
                )

            if group_id:
                try:
                    group_oid = ObjectId(group_id)
                except (InvalidId, TypeError, ValueError):
                    return JsonResponse({'status': 'error', 'message': 'Group not found.'}, status=404)
                group = Group.objects.filter(pk=group_oid).first()
                if not group:
                    return JsonResponse({'status': 'error', 'message': 'Group not found.'}, status=404)
                if not group.members.filter(user_id=u_id).exists():
                    return JsonResponse({'status': 'error', 'message': 'You are not a member of this group.'}, status=403)
                if not _can_access_owner_setting(sender, post.author, 'who_can_read', cache=access_cache):
                    return JsonResponse({'status': 'error', 'message': 'You cannot share this private post.'}, status=403)

                GroupMessage.objects.create(
                    group=group,
                    sender=sender,
                    body=f"moon-post:{post.id}",
                )
                if note:
                    GroupMessage.objects.create(
                        group=group,
                        sender=sender,
                        body=note,
                    )
                share_count = PostShare.objects.filter(post=post).count()
                return JsonResponse({
                    'status': 'success',
                    'share_count': share_count,
                    'group_id': str(group.id),
                    'group_name': group.name,
                    'chat_url': f'/group_chat/{group.id}/',
                    'message': f'Shared in {group.name}',
                })

            receiver = UserProfile.objects.filter(user_id=receiver_id).first()
            if not receiver:
                return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)

            if not _can_message_user(sender, receiver, cache=access_cache):
                return JsonResponse(
                    {'status': 'error', 'message': 'Messaging is unavailable for this recipient.'},
                    status=403,
                )
            if not _can_access_owner_setting(
                receiver,
                post.author,
                'who_can_read',
                cache=access_cache,
            ):
                return JsonResponse(
                    {'status': 'error', 'message': f'@{receiver.user_id} cannot view this private post.'},
                    status=403,
                )
            # 1. Chat mein message bhejna (save first so personal chat always reflects share)
            Message.objects.create(
                sender=sender,
                receiver=receiver,
                body=f"moon-post:{post.id}"
            )
            if note:
                Message.objects.create(
                    sender=sender,
                    receiver=receiver,
                    body=note,
                )

            # 2. Share Table mein entry + safe notification
            PostShare.objects.create(post=post, shared_by=sender, shared_to=receiver)
            if post.author.user_id != sender.user_id:
                try:
                    _create_notification(
                        user_id=post.author.user_id,
                        display_id=sender.user_id,
                        related_id=str(post.id),
                        notification_type='POST_SHARE',
                        message=f'shared your post with @{receiver.user_id}.',
                    )
                except Exception as notif_err:
                    print("POST SHARE NOTIF WARN:", notif_err)

            # Count safe check agar related manager ya field ho
            share_count = PostShare.objects.filter(post=post).count()

            return JsonResponse({
                'status': 'success',
                'share_count': share_count,
                'receiver_id': receiver.user_id,
                'chat_url': f'/personal_chat/{receiver.user_id}/',
                'message': f'Shared with @{receiver.user_id}',
            })
            
        except UserPost.DoesNotExist:
            return JsonResponse({'status': 'error', 'message': 'Post not found.'}, status=404)
        except UserProfile.DoesNotExist:
            return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)
        except Exception as e:
            print("ERROR IN SHARE:", str(e))
            return JsonResponse({'status': 'error', 'message': str(e)}, status=500)
            
    return JsonResponse({'status': 'error', 'message': 'Invalid method'}, status=405)


from django.shortcuts import render, redirect
from .models import UserProfile, Story
from django.utils import timezone
from datetime import timedelta

def view_stories(request, u_id):
    try:
        story_user = UserProfile.objects.get(user_id=u_id)
        logged_in_user_id = request.session.get('user_id')
        viewer = UserProfile.objects.filter(user_id=logged_in_user_id).first()
        if logged_in_user_id and viewer is None:
            return redirect('tm_enters')
        time_threshold = timezone.now() - timedelta(hours=24)
        stories_qs = Story.objects.filter(author=story_user, created_at__gt=time_threshold).order_by('created_at')
        stories = [
            story for story in stories_qs
            if _can_view_story(viewer, story)
        ]

        if not stories:
            return redirect('tm_feed_area')

        is_own_story = (logged_in_user_id == u_id)
        if (
            viewer
            and viewer.user_id != story_user.user_id
            and (
                story_user.blocked_users.filter(pk=viewer.pk).exists()
                or viewer.blocked_users.filter(pk=story_user.pk).exists()
            )
        ):
            return redirect('tm_feed_area')

        if logged_in_user_id and not is_own_story:
            logged_in_user_id = str(logged_in_user_id)
            for story in stories:
                mentions = [str(m) for m in (story.mentions or [])]
                if logged_in_user_id in mentions:
                    mention_back_users = request.session.get('mention_back_users', [])
                    story_owner_id = str(story_user.user_id)
                    if story_owner_id not in mention_back_users:
                        mention_back_users.append(story_owner_id)
                        request.session['mention_back_users'] = mention_back_users
                        request.session.modified = True
                    break

        start_id = request.GET.get('start_id')
        start_story_id = ''
        if start_id:
            start_story_id = str(start_id)
            if not any(str(story.id) == start_story_id for story in stories):
                return redirect('tm_profile', u_id=u_id)

        return render(request, 'core/TM view_stories.html', {
            'stories': stories,
            'story_user': story_user,
            'is_own_story': is_own_story,
            'logged_in_user_id': logged_in_user_id,
            'start_story_id': start_story_id,
            'can_reply_to_story': _can_access_owner_setting(
                viewer,
                story_user,
                'who_can_story_comment',
            ),
        })
    except UserProfile.DoesNotExist:
        return redirect('tm_feed_area')

def protected_story_media(request, story_id):
    try:
        story = _get_story_or_404(story_id)
    except Http404:
        return JsonResponse({'status': 'error', 'message': 'Story not found.'}, status=404)
    viewer = UserProfile.objects.filter(
        user_id=request.session.get('user_id'),
    ).first()
    if not _can_view_story(viewer, story):
        return JsonResponse(
            {'status': 'error', 'message': 'Story not found.'},
            status=404,
        )

    if not story.story_media:
        return JsonResponse(
            {'status': 'error', 'message': 'Story media not found.'},
            status=404,
        )
    content_type = mimetypes.guess_type(story.story_media.name)[0]
    try:
        media_handle = story.story_media.open('rb')
    except FileNotFoundError:
        return JsonResponse(
            {'status': 'error', 'message': 'Story media not found.'},
            status=404,
        )
    response = FileResponse(
        media_handle,
        content_type=content_type or 'application/octet-stream',
    )
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response

from django.http import JsonResponse
from .models import Story, UserProfile, StoryComment
import json
from django.views.decorators.csrf import csrf_exempt
from django.http import JsonResponse

@csrf_exempt
def record_story_view(request, story_id):
    if request.method == "POST":
        try:
            u_id = request.session.get('user_id')
            if not u_id:
                return JsonResponse({'status': 'error', 'message': 'Not authenticated'}, status=401)
            
            viewer = UserProfile.objects.get(user_id=u_id)
            story = _get_story_or_404(story_id)
            if not _can_view_story(viewer, story):
                return JsonResponse(
                    {'status': 'error', 'message': 'You cannot view this story.'},
                    status=403,
                )
            if viewer.user_id != story.author.user_id:
                StoryView.objects.create(
                    story=story,
                    viewer_id=viewer.user_id,
                )
                if not story.viewers.filter(pk=viewer.pk).exists():
                    story.viewers.add(viewer)
                story_view_count = StoryView.objects.filter(story=story).count()
                if story.privacy == 'public' and story_view_count in CONTENT_MILESTONES:
                    _notify_content_milestone(
                        story.author,
                        story.id,
                        'story',
                        story_view_count,
                        'views',
                        'who_can_story',
                    )
            
            return JsonResponse({'status': 'success'})
        except UserProfile.DoesNotExist:
            return JsonResponse({'status': 'error', 'message': 'User not found'}, status=404)
        except Exception as e:
            return JsonResponse({'status': 'error', 'message': str(e)}, status=500)
            
    return JsonResponse({'status': 'error', 'message': 'Method not allowed'}, status=405)

def get_story_viewers(request, story_id):
    """Get list of users who viewed a story"""
    try:
        story = _get_story_or_404(story_id)
        if request.session.get('user_id') != story.author.user_id:
            return JsonResponse(
                {'status': 'error', 'message': 'Only the story owner can see viewers.'},
                status=403,
            )
        viewers = story.viewers.all()
        view_counts = {}
        for story_view in StoryView.objects.filter(story=story):
            view_counts[story_view.viewer_id] = (
                view_counts.get(story_view.viewer_id, 0) + 1
            )
        viewer_data = []
        for viewer in viewers:
            viewer_data.append({
                'user_id': viewer.user_id,
                'first_name': viewer.first_name,
                'profile_pic': viewer.profile_picture.url if viewer.profile_picture else '/static/TMimage1/dd.png',
                'view_count': view_counts.get(viewer.user_id, 1),
            })
        return JsonResponse({
            'status': 'success',
            'viewers': viewer_data,
            'count': len(viewer_data),
            'total_views': sum(viewer['view_count'] for viewer in viewer_data),
        })
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=400)

@csrf_exempt
def add_story_comment(request, story_id):
    """Add comment to a story"""
    if request.method != 'POST':
        return JsonResponse({'status': 'error'}, status=405)
    
    try:
        data = json.loads(request.body)
        u_id = request.session.get('user_id')
        if not u_id:
            return JsonResponse({'status': 'error', 'message': 'Not authenticated'}, status=401)
        comment_text = data.get('comment', '').strip()
        
        if not comment_text:
            return JsonResponse({'status': 'error', 'message': 'Comment cannot be empty'}, status=400)
        
        story = _get_story_or_404(story_id)
        user = UserProfile.objects.get(user_id=u_id)
        if not _can_view_story(user, story):
            return JsonResponse({'status': 'error', 'message': 'You cannot view this story.'}, status=403)
        if not _can_access_owner_setting(user, story.author, 'who_can_story_comment'):
            return JsonResponse({'status': 'error', 'message': 'Story comments are disabled.'}, status=403)
        
        comment = StoryComment.objects.create(
            story=story,
            user=user,
            comment_text=comment_text
        )
        if story.author.user_id != user.user_id:
            _create_notification(
                user_id=story.author.user_id,
                display_id=user.user_id,
                related_id=str(story.id),
                notification_type='STORY_COMMENT',
                message=f'replied to your story: "{comment_text[:100]}"',
            )
        
        return JsonResponse({
            'status': 'success',
            'comment': {
                'user_id': user.user_id,
                'text': comment_text,
                'time': comment.created_at.isoformat()
            }
        })
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=400)

@require_POST
def send_story_message(request):
    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)

    try:
        if request.content_type == 'application/json':
            data = json.loads(request.body)
        else:
            data = request.POST
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'status': 'error', 'message': 'Invalid message request.'}, status=400)

    story_id = data.get('story_id')
    message_text = data.get('message', '')
    if not isinstance(message_text, str):
        return JsonResponse({'status': 'error', 'message': 'Message must be text.'}, status=400)
    message_text = message_text.strip()
    if not story_id or not message_text:
        return JsonResponse({'status': 'error', 'message': 'Story and message are required.'}, status=400)

    try:
        sender = UserProfile.objects.get(user_id=user_id)
        story = _get_story_or_404(story_id)
    except UserProfile.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Account not found.'}, status=404)
    except Http404:
        return JsonResponse({'status': 'error', 'message': 'Story not found.'}, status=404)

    if not _can_view_story(sender, story):
        return JsonResponse({'status': 'error', 'message': 'You cannot view this story.'}, status=403)
    if not _can_access_owner_setting(sender, story.author, 'who_can_story_comment'):
        return JsonResponse({'status': 'error', 'message': 'Story replies are disabled.'}, status=403)
    if sender.user_id == story.author.user_id:
        return JsonResponse({'status': 'error', 'message': 'You cannot reply to your own story.'}, status=403)

    blocked = (
        BlockList.objects.filter(blocker=sender, blocked=story.author).exists()
        or BlockList.objects.filter(blocker=story.author, blocked=sender).exists()
    )
    if blocked:
        return JsonResponse({'status': 'error', 'message': 'Story replies are unavailable in this chat.'}, status=403)
    if not _can_message_user(sender, story.author):
        return JsonResponse({'status': 'error', 'message': 'Messaging is unavailable by this user.'}, status=403)

    chat_message = Message.objects.create(
        sender=sender,
        receiver=story.author,
        body=f'moon-story:{story.id}\nReplied to your story: {message_text}',
    )
    return JsonResponse({
        'status': 'success',
        'message': {
            'id': str(chat_message.id),
            'receiver_id': story.author.user_id,
        },
    })

def get_story_comments(request, story_id):
    """Get all comments on a story"""
    try:
        story = get_object_or_404(Story, id=story_id)
        viewer_id = request.session.get('user_id')
        viewer = UserProfile.objects.filter(user_id=viewer_id).first()
        if not _can_view_story(viewer, story):
            return JsonResponse({'status': 'error', 'message': 'You cannot view this story.'}, status=403)
        comments = story.comments.all().order_by('-created_at')
        
        comment_data = []
        for comment in comments:
            comment_data.append({
                'user_id': comment.user.user_id,
                'first_name': comment.user.first_name,
                'profile_pic': comment.user.profile_picture.url if comment.user.profile_picture else '/static/TMimage1/dd.png',
                'text': comment.comment_text,
                'time': comment.created_at.isoformat()
            })
        return JsonResponse({'status': 'success', 'comments': comment_data})
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=400)
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from bson import ObjectId  # 👈 ObjectId import karna zaroori hai
from .models import Story

@csrf_exempt
def delete_story(request, story_id):
    if request.method == "POST":
        try:
            u_id = request.session.get('user_id')
            if not u_id:
                return JsonResponse({'status': 'error', 'message': 'Not authenticated'}, status=401)
            
            # MongoDB ObjectId conversion taaki ID safely match ho jaye
            try:
                obj_id = ObjectId(story_id)
            except Exception:
                obj_id = story_id

            story = Story.objects.get(id=obj_id)
            
            # Check karein ki logged-in user hi author hai
            if str(story.author.user_id) == str(u_id):
                story.delete()
                return JsonResponse({'status': 'success'})
            else:
                return JsonResponse({'status': 'error', 'message': 'Permission denied'}, status=403)
                
        except Story.DoesNotExist:
            return JsonResponse({'status': 'error', 'message': 'Story not found'}, status=404)
        except Exception as e:
            return JsonResponse({'status': 'error', 'message': str(e)}, status=500)
            
    return JsonResponse({'status': 'error', 'message': 'Method not allowed'}, status=405)

@csrf_exempt
def download_story(request, story_id):
    """Return story media as a downloadable file attachment."""
    try:
        u_id = request.session.get('user_id')
        if not u_id:
            return JsonResponse({'status': 'error', 'message': 'Not authenticated'}, status=401)

        # MongoDB ObjectId conversion
        try:
            obj_id = ObjectId(story_id)
        except Exception:
            obj_id = story_id

        story = Story.objects.get(id=obj_id)
        if not story.story_media:
            return JsonResponse({'status': 'error', 'message': 'Media not found'}, status=404)

        try:
            media_handle = story.story_media.open('rb')
        except FileNotFoundError:
            return JsonResponse({'status': 'error', 'message': 'File missing on server'}, status=404)

        filename = os.path.basename(story.story_media.name)
        download_name = f"TM_{filename}"
        response = FileResponse(media_handle, as_attachment=True, filename=download_name)
        return response
    except Story.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Story not found'}, status=404)
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


def _copy_story_to_memories(story):
    """Copy a finalized story and its playback metadata into Always Memories."""
    folder, _ = MemoryFolder.objects.get_or_create(
        user=story.author,
        memory_name='Memories',
    )
    existing_memory = StoryMemory.objects.filter(
        folder=folder,
        original_story=story,
    ).first()
    if existing_memory:
        return folder, True

    if not story.story_media:
        raise ValueError('Source media missing.')
    with story.story_media.open('rb') as source:
        memory = StoryMemory(
            folder=folder,
            media_type=story.media_type,
            original_story=story,
            music_title=story.music_title,
            music_artist=story.music_artist,
            music_url=story.music_url,
            music_start_seconds=story.music_start_seconds,
            music_duration_seconds=story.music_duration_seconds,
            music_embedded=story.music_embedded,
            caption=story.caption,
        )
        memory.story_media.save(
            os.path.basename(story.story_media.name),
            File(source),
            save=True,
        )
    return folder, False


@require_POST
def save_to_memories(request):
    """Save a story into a named MemoryFolder for the current user."""
    try:
        u_id = request.session.get('user_id')
        if not u_id:
            return JsonResponse({'status': 'error', 'message': 'Not authenticated'}, status=401)

        memory_name = request.POST.get('memory_name')
        story_id = request.POST.get('story_id')
        if not memory_name or not story_id:
            return JsonResponse({'status': 'error', 'message': 'Missing parameters'}, status=400)

        user_profile = UserProfile.objects.get(user_id=u_id)
        try:
            story = _get_story_or_404(story_id)
        except Http404:
            return JsonResponse({'status': 'error', 'message': 'Story not found.'}, status=404)
        if story.author_id != user_profile.id:
            return JsonResponse(
                {'status': 'error', 'message': 'Only the story owner can save it to Always Memories.'},
                status=403,
            )

        folder, already_saved = _copy_story_to_memories(story)
        return JsonResponse({
            'status': 'success',
            'folder_id': str(folder.id),
            'already_saved': already_saved,
        })
    except UserProfile.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'User not found'}, status=404)
    except Story.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Story not found'}, status=404)
    except Exception as e:
        print(f"SAVE MEMORY ERROR: {e}")
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


def get_memory_stories(request, folder_id):
    """Return JSON list of stories in a memory folder."""
    try:
        try:
            folder_id = ObjectId(str(folder_id))
        except (InvalidId, TypeError, ValueError):
            return JsonResponse(
                {'status': 'error', 'message': 'Memory folder not found.'},
                status=404,
            )
        folder = MemoryFolder.objects.get(id=folder_id)
        viewer = UserProfile.objects.filter(
            user_id=request.session.get('user_id'),
        ).first()
        if not _can_access_owner_setting(viewer, folder.user, 'who_can_read'):
            return JsonResponse(
                {'status': 'error', 'message': 'Memory folder not found.'},
                status=404,
            )
        items = []
        for s in folder.stories.all().order_by('-saved_at'):
            items.append({
                'memory_id': str(s.id),
                'media_url': s.story_media.url,
                'media_type': s.media_type,
                'saved_at': s.saved_at.isoformat(),
                'original_story_id': str(s.original_story.id) if s.original_story else None,
                'original_post_id': str(s.original_post.id) if s.original_post else None,
                'original_author': s.original_story.author.user_id if s.original_story else (
                    s.original_post.author.user_id if s.original_post else None
                ),
                'music_title': s.music_title or '',
                'music_artist': s.music_artist or '',
                'music_url': s.music_url or '',
                'music_start_seconds': s.music_start_seconds,
                'music_duration_seconds': s.music_duration_seconds,
                'music_embedded': s.music_embedded,
                'caption': s.caption or '',
            })
        return JsonResponse({'status': 'success', 'stories': items})
    except MemoryFolder.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Folder not found'}, status=404)
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@require_POST
def delete_memory(request, memory_id):
    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Not authenticated'}, status=401)

    try:
        memory_object_id = ObjectId(str(memory_id))
    except (InvalidId, TypeError, ValueError):
        return JsonResponse({'status': 'error', 'message': 'Memory not found.'}, status=404)

    memory = StoryMemory.objects.filter(id=memory_object_id).first()
    if not memory:
        return JsonResponse({'status': 'error', 'message': 'Memory not found.'}, status=404)
    if memory.folder.user.user_id != user_id:
        return JsonResponse({'status': 'error', 'message': 'You cannot delete this memory.'}, status=403)

    if memory.story_media:
        memory.story_media.delete(save=False)
    memory.delete()
    return JsonResponse({'status': 'success'})

# --- views.py ke andar profile_view function ko update karein ---
from django.http import JsonResponse
from .models import UserProfile, UserPost, BlockList, follower_following, QA_Session, VoiceNote, MemoryFolder
from django.shortcuts import render, redirect, get_object_or_404
from django.views.decorators.http import require_POST
from django.contrib.auth.decorators import login_required

def profile_view(request, u_id=None):
    my_id = request.session.get('user_id')
    if not my_id:
        return redirect('tm_enters')

    me = UserProfile.objects.get(user_id=my_id)
    if u_id is None or u_id == my_id:
        target_user = me
        is_own_profile = True
        u_id = my_id
    else:
        target_user = get_object_or_404(UserProfile, user_id=u_id)
        is_own_profile = False

    if is_own_profile:
        is_blocked_by_me = False
        is_blocked_by_target = False
        is_following = False
        is_follower_of_me = False
        is_outgoing_request = False
        incoming_request_from_target = False
        pending_track_requests = _pending_track_requests_for(my_id)
        can_view_content = True
        show_real_stats = True
        can_pick_chat = False
    else:
        is_blocked_by_me = me.blocked_users.filter(pk=target_user.pk).exists()
        is_blocked_by_target = target_user.blocked_users.filter(pk=me.pk).exists()

        if is_blocked_by_me or is_blocked_by_target:
            return render(request, 'core/TM blocked  error.html', {
                'target_id': u_id,
                'is_blocked_by_me': is_blocked_by_me
            })

        access_cache = {}
        is_following = follower_following.objects.filter(follower_id=my_id, following_id=u_id).exists()
        is_follower_of_me = follower_following.objects.filter(follower_id=u_id, following_id=my_id).exists()
        access_cache[('follow', my_id, u_id)] = (is_following, is_follower_of_me)
        is_outgoing_request = TrackRequest.objects.filter(requester_id=my_id, target_id=u_id).exists()
        incoming_request_from_target = TrackRequest.objects.filter(requester_id=u_id, target_id=my_id).exists()
        pending_track_requests = []

        can_view_content = True
        show_real_stats = True

        if hasattr(target_user, 'who_can_read') and target_user.who_can_read:
            if not _can_access_owner_setting(me, target_user, 'who_can_read', cache=access_cache):
                can_view_content = False
                show_real_stats = False

        # 🟢 CHAT PRIVACY LOGIC (Everyone, Noone, My Following)
        can_pick_chat = _can_message_user(me, target_user, cache=access_cache)
        if not can_pick_chat:
            can_pick_chat = Message.objects.filter(
                Q(sender=me, receiver=target_user) | Q(sender=target_user, receiver=me)
            ).exists()

    if can_view_content:
        posts = list(UserPost.objects.filter(author=target_user).order_by('-created_at'))
        market_products = list(Product.objects.filter(seller=target_user).order_by('-created_at'))
        user_qa_sessions = list(QA_Session.objects.filter(author=target_user).prefetch_related('answers').order_by('-created_at'))
        voice_notes = list(VoiceNote.objects.filter(user=target_user).order_by('-created_at'))
        p_count = len(posts)
    else:
        posts, market_products, user_qa_sessions, voice_notes, p_count = [], [], [], [], 0

    if show_real_stats or is_own_profile:
        f_count = follower_following.objects.filter(following_id=u_id).count()
        fg_count = follower_following.objects.filter(follower_id=u_id).count()
    else:
        f_count, fg_count = 0, 0

    memory_folders = list(MemoryFolder.objects.filter(user=target_user).order_by('-created_at'))
    if can_view_content and memory_folders:
        memory_stories = list(
            StoryMemory.objects.filter(folder__in=memory_folders).order_by('-saved_at')
        )
    else:
        memory_stories = []

    profile_live_radios = _load_profile_live_radios(
        me,
        target_user,
        is_own_profile,
        can_view_content,
        access_cache if not is_own_profile else {},
    )

    context = {
        'is_blocked': is_blocked_by_me,
        'user': target_user,
        'me': me,
        'is_own_profile': is_own_profile,
        'posts': posts,
        'market_products': market_products,
        'user_qa_sessions': user_qa_sessions,
        'voice_notes': voice_notes,
        'profile_live_radios': profile_live_radios,
        'initial_tab': (request.GET.get('tab') or '').strip(),
        'post_count': p_count,
        'followers_count': f_count,
        'following_count': fg_count,
        'is_following': is_following,
        'is_follower_of_me': is_follower_of_me,
        'is_outgoing_request': is_outgoing_request,
        'incoming_request_from_target': incoming_request_from_target,
        'pending_track_requests': pending_track_requests,
        'can_view_content': can_view_content,
        'can_pick_chat': can_pick_chat, # 🟢 Passed to template
        'share_users': _get_moon_mates_for_user(me, limit=50, include_public_fallback=True) if (can_view_content or is_own_profile) else [],
        'my_groups': _get_user_groups_for_share(me) if (can_view_content or is_own_profile) else [],
        'memory_folders': memory_folders,
        'memory_stories': memory_stories,
    }

    return render(request, 'core/TM Profile.html', context)

def toggle_block_user(request):
    if request.method != "POST":
        return JsonResponse({'status': 'error', 'message': 'POST required.'}, status=405)
    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)

    try:
        data = json.loads(request.body)
        target_id = data.get('target_user_id')
        me = UserProfile.objects.get(user_id=user_id)
        target_user = UserProfile.objects.get(user_id=target_id)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'status': 'error', 'message': 'Invalid block request.'}, status=400)
    except UserProfile.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)

    if me.pk == target_user.pk:
        return JsonResponse({'status': 'error', 'message': 'You cannot block your own account.'}, status=400)

    block_query = BlockList.objects.filter(blocker=me, blocked=target_user)
    if block_query.exists() or me.blocked_users.filter(pk=target_user.pk).exists():
        block_query.delete()
        me.blocked_users.remove(target_user)
        return JsonResponse({'status': 'success', 'action': 'unblocked'})

    BlockList.objects.get_or_create(blocker=me, blocked=target_user)
    me.blocked_users.add(target_user)
    _remove_follow_relationships(me.user_id, target_user.user_id)
    return JsonResponse({'status': 'success', 'action': 'blocked'})


from django.shortcuts import render, redirect
from .models import UserProfile

def account_center_view(request):
    # Check if user is logged in
    user_id = request.session.get('user_id')
    if not user_id:
        return redirect('login')

    try:
        user = UserProfile.objects.get(user_id=user_id)
        
        # Agar aap multi-account switch feature de rahe hain:
        # Hum un accounts ko dhoondenge jo same phone number se jude hain
        connected_accounts = UserProfile.objects.filter(owner_phone=user.owner_phone)
        
        context = {
            'user': user,
            'connected_accounts': connected_accounts
        }
        return render(request, 'core/TM acc Center.html', context)
        
    except UserProfile.DoesNotExist:
        return redirect('login')

from django.shortcuts import render
from django.http import JsonResponse
from .models import UserProfile, DPHistory

def _archive_profile_picture(user):
    if not user.profile_picture:
        return
    current_image = user.profile_picture
    current_image.open('rb')
    try:
        history = DPHistory(user=user)
        history.image.save(
            os.path.basename(current_image.name),
            ContentFile(current_image.read()),
            save=True,
        )
    finally:
        current_image.close()


# 📸 1. View to display storage
def dp_storage_view(request):
    u_id = request.session.get('user_id')
    if not u_id:
        return redirect('tm_enters')
    user = get_object_or_404(UserProfile, user_id=u_id)
    
    # Sirf history uthao aur dikha do
    history = DPHistory.objects.filter(user=user).order_by('-saved_at')
    
    return render(request, 'core/TM dp storage.html', {'history': history})

# 🔄 2. API to repeat DP
def repeat_dp_api(request):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'POST required.'}, status=405)
    u_id = request.session.get('user_id')
    if not u_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)

    user = get_object_or_404(UserProfile, user_id=u_id)
    selected_history = get_object_or_404(
        DPHistory,
        id=request.POST.get('dp_id'),
        user=user,
    )
    _archive_profile_picture(user)
    selected_history.image.open('rb')
    try:
        user.profile_picture.save(
            os.path.basename(selected_history.image.name),
            ContentFile(selected_history.image.read()),
            save=False,
        )
    finally:
        selected_history.image.close()
    user.profile_pic = user.profile_picture
    user.save()
    _notify_profile_picture_changed(user)
    return JsonResponse({'status': 'success'})

# 📤 3. Nayi DP upload karte waqt (Aapke Profile Edit View mein ye dalo)
from django.shortcuts import render, redirect
from .models import UserProfile, DPHistory

def update_profile_pic(request):
    u_id = request.session.get('user_id')
    if not u_id:
        return redirect('tm_enters')
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'POST required.'}, status=405)

    new_photo = request.FILES.get('new_dp')
    if not new_photo:
        return JsonResponse({'status': 'error', 'message': 'Profile picture is required.'}, status=400)

    user = get_object_or_404(UserProfile, user_id=u_id)
    _archive_profile_picture(user)
    user.profile_picture = new_photo
    user.profile_pic = new_photo
    user.save()
    _notify_profile_picture_changed(user)
    return redirect('dp_storage')

from django.shortcuts import render, redirect
from django.utils import timezone
from datetime import timedelta
from .models import UserProfile

# 1. Rest Time Set Karne ka View
def set_rest_time(request):
    if request.method == "POST":
        u_id = request.session.get('user_id')
        minutes = int(request.POST.get('rest_option', 0))
        
        user = UserProfile.objects.get(user_id=u_id)
        # Naya time set karo: Current Time + Selected Minutes
        user.rest_until = timezone.now() + timedelta(minutes=minutes)
        user.save()
        
        return redirect('tm_rest_status')
    
    return render(request, 'core/TM rest time.html')

# 2. Rest Status View (Wait till or Go Ahead)
def tm_rest_status(request):
    u_id = request.session.get('user_id')
    user = UserProfile.objects.get(user_id=u_id)
    
    # Agar rest khatam ho gaya hai toh seedha profile par bhej do
    if not user.is_on_rest():
        return redirect('profile')
        
    context = {
        'user': user,
        'remaining': user.rest_until # Frontend par countdown ke liye
    }
    return render(request, 'core/TM Rest.html', context)

from django.http import JsonResponse
from .models import BlockList, UserProfile

def block_user_view(request):
    current_u_id = request.session.get('user_id')
    if not current_u_id:
        if request.method == 'POST':
            return JsonResponse({'status': 'error', 'message': 'Unauthorized'}, status=401)
        return redirect('tm_enters')

    blocker_user = get_object_or_404(UserProfile, user_id=current_u_id)
    if request.method == 'GET':
        for blocked_user in blocker_user.blocked_users.all():
            BlockList.objects.get_or_create(
                blocker=blocker_user,
                blocked=blocked_user,
            )
        blocked_items = BlockList.objects.filter(blocker=blocker_user).select_related('blocked').order_by('-created_at')
        return render(
            request,
            'core/TM blocked id storage.html',
            {'blocked_items': blocked_items},
        )
    if request.method == 'POST':
        target_user = get_object_or_404(
            UserProfile,
            user_id=request.POST.get('target_user_id'),
        )
        if blocker_user.pk == target_user.pk:
            return JsonResponse({'status': 'error', 'message': 'You cannot block your own account.'}, status=400)
        _, created = BlockList.objects.get_or_create(
            blocker=blocker_user,
            blocked=target_user,
        )
        blocker_user.blocked_users.add(target_user)
        _remove_follow_relationships(
            blocker_user.user_id,
            target_user.user_id,
        )
        return JsonResponse({
            'status': 'success' if created else 'info',
            'message': 'User blocked successfully' if created else 'User already blocked',
        })

    return JsonResponse({'status': 'error', 'message': 'Invalid request.'}, status=405)


def unblock_user_api(request):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'POST required.'}, status=405)
    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Unauthorized'}, status=401)
    block_id = request.POST.get('block_id')
    try:
        block_object_id = ObjectId(str(block_id))
        block_entry = BlockList.objects.get(pk=block_object_id)
    except (BlockList.DoesNotExist, InvalidId, TypeError, ValueError):
        return JsonResponse({'status': 'error', 'message': 'Record not found'}, status=404)
    if block_entry.blocker.user_id != user_id:
        return JsonResponse({'status': 'error', 'message': 'Record not found'}, status=404)
    block_entry.blocker.blocked_users.remove(block_entry.blocked)
    block_entry.delete()
    return JsonResponse({'status': 'success'})

# Personal Details View
def personal_details(request):
    if request.method != 'GET':
        return HttpResponseNotAllowed(['GET'])

    user_id = request.session.get('user_id')
    if not user_id:
        return redirect('tm_enters')

    user = get_object_or_404(UserProfile, user_id=user_id)
    private_details = user.private_personal_details or {}
    dob = user.dob or user.birthday
    details = {
        'first_name': private_details.get('first_name', user.first_name or ''),
        'last_name': private_details.get('last_name', user.last_name or ''),
        'gender': private_details.get('gender', user.gender or ''),
        'email': private_details.get('email', user.email or user.email_address or ''),
        'phone': private_details.get('phone', user.phone or user.phone_number or ''),
        'contact_method': private_details.get('contact_method', user.contact_method or ''),
        'dob': private_details.get('dob', dob.isoformat() if dob else ''),
        'user_expectation': private_details.get(
            'user_expectation',
            user.user_expectation or '',
        ),
        'address_line_1': private_details.get(
            'address_line_1',
            user.address_line_1 or '',
        ),
        'city': private_details.get('city', user.city or ''),
        'zip_code': private_details.get('zip_code', user.zip_code or ''),
        'country': private_details.get('country', user.country or ''),
        'location': private_details.get('location', user.location or ''),
        'website_link': private_details.get('website_link', user.website_link or ''),
        'social_handle': private_details.get('social_handle', user.social_handle or ''),
        'other_info': private_details.get('other_info', user.other_info or ''),
    }
    return render(request, 'core/TM personal details.html', {
        'user': user,
        'details': details,
    })


def account_security_view(request):
    user_id = request.session.get('user_id')
    if not user_id:
        return redirect('tm_enters')
    user = get_object_or_404(UserProfile, user_id=user_id)
    return render(request, 'core/TM password security.html', {
        'user': user,
        'has_password': bool(user.password),
        'password_history': PasswordChangeHistory.objects.filter(
            user=user,
        ).order_by('-changed_at'),
    })


def information_permissions_view(request):
    user_id = request.session.get('user_id')
    if not user_id:
        return redirect('tm_enters')
    user = get_object_or_404(UserProfile, user_id=user_id)

    audience_labels = {
        'all_over': 'Everyone',
        'trackers': 'Followers',
        'no_one': 'Nobody',
        'custom': 'Selected people',
    }
    permission_fields = (
        ('Stories', 'who_can_story'),
        ('Post comments', 'who_can_comment'),
        ('Story replies', 'who_can_story_comment'),
        ('Post likes', 'who_can_like'),
        ('Like counts', 'who_can_see_like'),
        ('Group invites', 'who_can_add_group'),
        ('Reading posts', 'who_can_read'),
        ('Sharing posts', 'who_can_share'),
        ('Messages', 'who_can_message'),
        ('Radio', 'who_can_radio'),
    )
    permissions = [
        {
            'label': label,
            'audience': audience_labels.get(
                getattr(user, field_name, ''),
                'Not configured',
            ),
        }
        for label, field_name in permission_fields
    ]
    selected_ids = user.custom_selected_users
    if not isinstance(selected_ids, list):
        selected_ids = []
    selected_ids = [
        value.strip()
        for value in selected_ids
        if isinstance(value, str) and value.strip()
    ]
    selected_people = list(
        UserProfile.objects.filter(user_id__in=selected_ids)
        .only('user_id', 'first_name', 'last_name')
    )
    approval_requests = list(
        LoginApprovalRequest.objects.filter(user=user)
        .order_by('-created_at')[:25]
    )
    return render(request, 'core/TM information permissions.html', {
        'user': user,
        'permissions': permissions,
        'selected_people': selected_people,
        'approval_requests': approval_requests,
        'has_custom_selection': bool(selected_ids),
    })

from django.shortcuts import render, get_object_or_404, redirect
from django.http import JsonResponse
import json
from .models import UserProfile, UserPost, PostLike, follower_following, PostComment  # Adjust model names as per your setup

def show_user_posts(request, user_id):
    u_id = request.session.get('user_id')
    me = UserProfile.objects.filter(user_id=u_id).first()
    target_user = get_object_or_404(UserProfile, user_id=user_id)
    access_cache = {}
    if not _can_access_owner_setting(me, target_user, 'who_can_read', cache=access_cache):
        return redirect('tm_profile', u_id=user_id)
    user_posts = UserPost.objects.filter(author=target_user).select_related('author').order_by('-created_at')
    user_posts = list(user_posts)
    selected_post_id = request.GET.get('post_id', '').strip()
    if selected_post_id:
        selected_post = next(
            (post for post in user_posts if str(post.id) == selected_post_id),
            None,
        )
        if selected_post is None:
            raise Http404('Post not found.')
        if me and me.user_id != target_user.user_id:
            _, created = PostView.objects.get_or_create(
                post=selected_post,
                viewer_id=me.user_id,
            )
            post_view_count = PostView.objects.filter(post=selected_post).count()
            if created and post_view_count in CONTENT_MILESTONES:
                _post_milestone_notification(selected_post, post_view_count, 'views')
    _attach_post_star_state(user_posts, me)
    _attach_post_interaction_data(user_posts)
    can_view_likes = _can_access_owner_setting(me, target_user, 'who_can_see_like', cache=access_cache)
    can_comment = _can_access_owner_setting(me, target_user, 'who_can_comment', cache=access_cache)
    can_like = _can_access_owner_setting(me, target_user, 'who_can_like', cache=access_cache)
    can_share = _can_access_owner_setting(me, target_user, 'who_can_share', cache=access_cache)
    for post in user_posts:
        post.can_view_likes = can_view_likes
        post.can_comment = can_comment
        post.can_like = can_like
        post.can_share = can_share
        post.can_save_to_gallery = True

    # Liked Post IDs for persistent heart state
    user_liked_post_ids = PostLike.objects.filter(user=me).values_list('post_id', flat=True) if me else []

    # Moon Mates list for internal sharing (prioritizes followed, trackers, recent DM chats)
    my_friends = _get_moon_mates_for_user(me, limit=60, include_public_fallback=False) if me else []
    my_groups = _get_user_groups_for_share(me) if me else []

    context = {
        'me': me,
        'target_user': target_user,
        'posts': user_posts,
        'selected_post_id': selected_post_id,
        'user_liked_post_ids': list(user_liked_post_ids),
        'my_friends': my_friends,
        'my_groups': my_groups,
    }
    return render(request, 'core/TM show post.html', context)

from django.views.decorators.csrf import csrf_exempt
from bson import ObjectId

def go_off_view(request):
    u_id = request.session.get('user_id')
    if not u_id: return redirect('tm_enters')

    if request.method == "POST":
        action = request.POST.get('action')
        user_profile = UserProfile.objects.get(user_id=u_id)

        if action == "logout":
            # 🚪 Sirf Session clear karo
            request.session.flush()
            return JsonResponse({'status': 'success', 'url': '/tm_enters/?logged_out=1'})

        elif action == "deactivate":
            # ⚠️ Database se hamesha ke liye delete
            user_profile.delete()
            request.session.flush()
            return JsonResponse({'status': 'success', 'url': '/tm_enters/?logged_out=1'})

    return render(request, 'core/TM go to off.html', {'current_user_id': u_id})



def notify_view(request):
    u_id = request.session.get('user_id')
    if not u_id:
        return redirect('tm_enters')

    notifications_list = list(
        Notification.objects.filter(user_id=u_id).order_by('-created_at'),
    )
    unread_count = sum(not notification.is_read for notification in notifications_list)

    if notifications_list:
        sender_ids = {
            notification.display_id
            for notification in notifications_list
            if notification.display_id
        }
        profile_map = {
            profile.user_id: profile
            for profile in UserProfile.objects.filter(user_id__in=sender_ids)
        }
        for notification in notifications_list:
            notification.sender_profile = profile_map.get(notification.display_id)

        unread_ids = [
            notification.id
            for notification in notifications_list
            if not notification.is_read
        ]
        if unread_ids:
            Notification.objects.filter(id__in=unread_ids).update(is_read=True)

    incoming_requests = _pending_track_requests_for(u_id)
    my_following_ids = set(
        follower_following.objects.filter(follower_id=u_id).values_list('following_id', flat=True)
    )
    my_outgoing_request_ids = set(
        TrackRequest.objects.filter(requester_id=u_id).values_list('target_id', flat=True)
    )

    return render(request, 'core/TM notify.html', {
        'notifications': notifications_list,
        'unread_count': unread_count,
        'incoming_requests': incoming_requests,
        'my_following_ids': my_following_ids,
        'my_outgoing_request_ids': my_outgoing_request_ids,
    })

def user_list_view(request, list_type, u_id):
    try:
        logged_in_user = request.session.get('user_id')
        if not logged_in_user:
            return redirect('tm_enters')
        target_user = UserProfile.objects.get(user_id=u_id)
        if target_user.user_id != logged_in_user:
            viewer = UserProfile.objects.filter(user_id=logged_in_user).first()
            if not viewer or not _can_access_owner_setting(viewer, target_user, 'who_can_read'):
                return redirect('tm_profile', u_id=u_id)

        if list_type == 'followers':
            ids = follower_following.objects.filter(following_id=u_id).values_list('follower_id', flat=True)
            heading = "They track you" if u_id == logged_in_user else f"Tracking @{u_id}"
        else:
            ids = follower_following.objects.filter(follower_id=u_id).values_list('following_id', flat=True)
            heading = "You track them" if u_id == logged_in_user else f"Followed by @{u_id}"

        friends_profiles = UserProfile.objects.filter(user_id__in=list(ids))
        
        # Talk Button logic (Optional: check if mutual)
        for friend in friends_profiles:
            # Check if both follow each other
            friend.is_mutual = follower_following.objects.filter(follower_id=logged_in_user, following_id=friend.user_id).exists() and \
                               follower_following.objects.filter(follower_id=friend.user_id, following_id=logged_in_user).exists()

        return render(request, 'core/TM user_list.html', {
            'friends': friends_profiles,
            'heading': heading,
            'target_user': target_user
        })
    except Exception as e:
        print(f"Error: {e}")
        return redirect('my_profile')

from django.http import JsonResponse
from django.shortcuts import render
from .models import UserProfile, Story


def get_mention_back_users_from_viewed_stories(u_id):
    """Return recent authors who mentioned the current user in stories they viewed."""
    if not u_id:
        return []

    try:
        viewer = UserProfile.objects.get(user_id=u_id)
    except UserProfile.DoesNotExist:
        return []

    time_threshold = timezone.now() - timedelta(hours=48)
    back_user_ids = set()
    recent_viewed_stories = Story.objects.filter(viewers=viewer, created_at__gte=time_threshold).exclude(author=viewer)

    for story in recent_viewed_stories:
        mentions = story.mentions or []
        normalized_mentions = [str(m) for m in mentions if m]
        if str(u_id) in normalized_mentions:
            back_user_ids.add(str(story.author.user_id))

    return list(back_user_ids)


def merge_mention_back_users(request, current_u_id, mentions_list):
    normalized_mentions = [str(m) for m in mentions_list if m]

    session_back_users = request.session.get('mention_back_users', []) or []
    if isinstance(session_back_users, (list, tuple, set)):
        session_back_users = list(session_back_users)
    else:
        session_back_users = [session_back_users]

    mention_back_users = get_mention_back_users_from_viewed_stories(current_u_id)
    for back_user in session_back_users + mention_back_users:
        back_user = str(back_user)
        if back_user and back_user not in normalized_mentions:
            normalized_mentions.append(back_user)

    return normalized_mentions


def _normalize_story_mentions(author_user_id, mentions):
    if not isinstance(mentions, (list, tuple, set)):
        return []

    candidate_ids = list(dict.fromkeys(
        str(mention).strip()
        for mention in mentions
        if mention and str(mention).strip() and str(mention).strip() != str(author_user_id)
    ))
    valid_ids = set(
        UserProfile.objects.filter(user_id__in=candidate_ids)
        .values_list('user_id', flat=True)
    )
    return [user_id for user_id in candidate_ids if user_id in valid_ids]


def _notify_story_mentions(story):
    for mentioned_user_id in story.mentions or []:
        _create_notification(
            user_id=mentioned_user_id,
            display_id=story.author.user_id,
            related_id=str(story.id),
            notification_type='STORY_MENTION',
            message=f'@{story.author.user_id} mentioned you in a story.',
            unique=True,
        )


def upload_story(request):
    if request.method == 'GET':
        return render(request, 'core/TM story.html')

    if request.method == 'POST':
        try:
            story_file = request.FILES.get('story_file')
            u_id = request.session.get('user_id')

            # Check 1: User login
            if not u_id:
                return JsonResponse({'status': 'error', 'message': 'User session expired'}, status=401)

            # Check 2: File existence
            if not story_file:
                return JsonResponse({'status': 'error', 'message': 'No file received'}, status=400)

            # 🟢 UPDATED: File type logic (GIF ko 'video' maano taaki loop/play ho)
            ext = story_file.name.split('.')[-1].lower()
            m_type = 'video' if ext in ['mp4', 'mov', 'webm', 'gif'] else 'image'

            # 🟢 Database Save Logic
            # Ensure hum UserProfile instance pass kar rahe hain
            user_profile = UserProfile.objects.get(user_id=u_id)
            
            # 🎵 Music data extract karo agar bheja ho
            music_data = None
            music_title = None
            music_artist = None
            music_url = None
            music_start_seconds = 0.0
            music_duration_seconds = 15
            music_embedded = False
            
            if request.POST.get('music_data'):
                try:
                    music_data = json.loads(request.POST.get('music_data'))
                    if not isinstance(music_data, dict):
                        raise ValueError('Music selection must be an object.')
                    music_title = music_data.get('title', '')
                    music_artist = music_data.get('artist', '')
                    music_url = music_data.get('preview', '')
                    music_start_seconds = float(music_data.get('start', 0))
                    music_duration_seconds = int(music_data.get('duration', 15))
                    if (
                        not math.isfinite(music_start_seconds)
                        or music_start_seconds < 0
                        or music_start_seconds > 30
                    ):
                        raise ValueError('Song start point is invalid.')
                    if music_duration_seconds not in {10, 15, 20, 30}:
                        raise ValueError('Song clip duration is invalid.')
                    music_embedded = request.POST.get('music_embedded') == '1'
                    if music_embedded and m_type != 'video':
                        raise ValueError('A story with embedded music must be uploaded as a video.')
                except (TypeError, ValueError, json.JSONDecodeError) as error:
                    return JsonResponse(
                        {'status': 'error', 'message': str(error) or 'Invalid song selection.'},
                        status=400,
                    )

            mentions_list = []
            if request.POST.get('mentions'):
                try:
                    mentions_list = json.loads(request.POST.get('mentions')) or []
                except:
                    mentions_list = []

            mentions_list = merge_mention_back_users(request, u_id, mentions_list)
            mentions_list = _normalize_story_mentions(u_id, mentions_list)

            request.session.pop('mention_back_users', None)

            # Story save karo with music and mentions data
            story = Story.objects.create(
                author=user_profile, 
                story_media=story_file,
                media_type=m_type,
                music_title=music_title,
                music_artist=music_artist,
                music_url=music_url,
                music_start_seconds=music_start_seconds,
                music_duration_seconds=music_duration_seconds,
                music_embedded=music_embedded,
                mentions=mentions_list
            )
            _copy_story_to_memories(story)
            _notify_story_mentions(story)
            follower_ids = follower_following.objects.filter(
                following_id=user_profile.user_id,
            ).values_list('follower_id', flat=True)
            for follower_id in follower_ids:
                if _can_view_story(
                    UserProfile.objects.filter(user_id=follower_id).first(),
                    story,
                ):
                    _create_notification(
                        user_id=follower_id,
                        display_id=user_profile.user_id,
                        related_id=str(story.id),
                        notification_type='STORY_ALERT',
                        message='shared a new story.',
                    )
            
            return JsonResponse({'status': 'success'})

        except UserProfile.DoesNotExist:
            return JsonResponse({'status': 'error', 'message': 'Profile not found'}, status=404)
        except Exception as e:
            print(f"STORY UPLOAD ERROR: {e}")
            return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@require_POST
def add_story_to_yours(request, story_id):
    current_user_id = request.session.get('user_id')
    if not current_user_id:
        return JsonResponse({'status': 'error', 'message': 'User session expired'}, status=401)

    viewer = UserProfile.objects.filter(user_id=current_user_id).first()
    if not viewer:
        return JsonResponse({'status': 'error', 'message': 'Profile not found'}, status=404)

    original_story = _get_story_or_404(story_id)
    if (
        viewer.user_id == original_story.author.user_id
        or viewer.user_id not in [str(user_id) for user_id in (original_story.mentions or [])]
        or not _can_view_story(viewer, original_story)
    ):
        return JsonResponse({'status': 'error', 'message': 'You cannot add this story'}, status=403)

    if not original_story.story_media:
        return JsonResponse({'status': 'error', 'message': 'Story media not found'}, status=404)

    new_story = Story(
        author=viewer,
        media_type=original_story.media_type,
        caption=original_story.caption,
        privacy='public',
        mentions=[],
        hashtags=[],
        music_title=original_story.music_title,
        music_artist=original_story.music_artist,
        music_url=original_story.music_url,
        music_start_seconds=original_story.music_start_seconds,
        music_duration_seconds=original_story.music_duration_seconds,
        music_embedded=original_story.music_embedded,
    )
    try:
        with original_story.story_media.open('rb') as source:
            new_story.story_media.save(
                os.path.basename(original_story.story_media.name),
                File(source),
                save=True,
            )
        _copy_story_to_memories(new_story)
    except Exception as error:
        print(f"ADD STORY TO YOURS ERROR: {error}")
        return JsonResponse(
            {'status': 'error', 'message': str(error)},
            status=500,
        )

    follower_ids = follower_following.objects.filter(
        following_id=viewer.user_id,
    ).values_list('follower_id', flat=True)
    for follower_id in follower_ids:
        if _can_view_story(UserProfile.objects.filter(user_id=follower_id).first(), new_story):
            _create_notification(
                user_id=follower_id,
                display_id=viewer.user_id,
                related_id=str(new_story.id),
                notification_type='STORY_ALERT',
                message='shared a new story.',
            )

    return JsonResponse({
        'status': 'success',
        'story_id': str(new_story.id),
        'user_id': viewer.user_id,
    })

from django.shortcuts import render, redirect
from django.http import JsonResponse
from datetime import datetime


def _update_user_id_references(old_user_id, new_user_id, user):
    former_user_ids = user.former_user_ids or []
    if old_user_id not in former_user_ids:
        former_user_ids.append(old_user_id)
        user.former_user_ids = former_user_ids
        user.save(update_fields=['former_user_ids'])

    follower_following.objects.filter(follower_id=old_user_id).update(
        follower_id=new_user_id,
    )
    follower_following.objects.filter(following_id=old_user_id).update(
        following_id=new_user_id,
    )
    TrackRequest.objects.filter(requester_id=old_user_id).update(
        requester_id=new_user_id,
    )
    TrackRequest.objects.filter(target_id=old_user_id).update(
        target_id=new_user_id,
    )
    Notification.objects.filter(user_id=old_user_id).update(user_id=new_user_id)
    Notification.objects.filter(sender_id=old_user_id).update(sender_id=new_user_id)
    Notification.objects.filter(display_id=old_user_id).update(display_id=new_user_id)
    StoryView.objects.filter(viewer_id=old_user_id).update(viewer_id=new_user_id)
    PostView.objects.filter(viewer_id=old_user_id).update(viewer_id=new_user_id)
    SearchHistory.objects.filter(searched_user_id=old_user_id).update(
        searched_user_id=new_user_id,
    )
    old_id_mention = re.compile(rf'(?<![\w])@{re.escape(old_user_id)}(?![\w])')
    old_id_profile_link = re.compile(
        rf'(?P<prefix>moon-profile:|/tm_profile/|[?&]u_id=){re.escape(old_user_id)}(?=$|[\s/?&#])',
    )
    for notification in Notification.objects.all():
        message = notification.message or ''
        updated_message = old_id_mention.sub(f'@{new_user_id}', message)
        if updated_message != message:
            notification.message = updated_message
            notification.save(update_fields=['message'])

    for profile in UserProfile.objects.exclude(pk=user.pk):
        selected_users = profile.custom_selected_users or []
        if isinstance(selected_users, list) and old_user_id in selected_users:
            profile.custom_selected_users = [
                new_user_id if selected_id == old_user_id else selected_id
                for selected_id in selected_users
            ]
            profile.save(update_fields=['custom_selected_users'])

    for story in Story.objects.all():
        mentions = story.mentions or []
        if old_user_id in mentions:
            story.mentions = [
                new_user_id if mention == old_user_id else mention
                for mention in mentions
            ]
            story.save(update_fields=['mentions'])

    for group in Group.objects.all():
        changed = False
        admin_ids = group.admin_ids or []
        if isinstance(admin_ids, list) and old_user_id in admin_ids:
            group.admin_ids = [
                new_user_id if admin_id == old_user_id else admin_id
                for admin_id in admin_ids
            ]
            changed = True
        member_blocks = group.member_blocks or {}
        if isinstance(member_blocks, dict) and old_user_id in member_blocks:
            member_blocks[new_user_id] = member_blocks.pop(old_user_id)
            changed = True
        for blocked_ids in member_blocks.values() if isinstance(member_blocks, dict) else []:
            if isinstance(blocked_ids, list) and old_user_id in blocked_ids:
                blocked_ids[:] = [
                    new_user_id if blocked_id == old_user_id else blocked_id
                    for blocked_id in blocked_ids
                ]
                changed = True
        if changed:
            group.member_blocks = member_blocks
            group.save(update_fields=['admin_ids', 'member_blocks'])

    for message in Message.objects.all():
        body = message.body or ''
        updated_body = old_id_mention.sub(f'@{new_user_id}', body)
        updated_body = old_id_profile_link.sub(
            lambda match: f'{match.group("prefix")}{new_user_id}',
            updated_body,
        )
        if updated_body != body:
            message.body = updated_body
            message.save(update_fields=['body'])
        deleted_for = message.deleted_for or []
        if isinstance(deleted_for, list) and old_user_id in deleted_for:
            message.deleted_for = [
                new_user_id if deleted_id == old_user_id else deleted_id
                for deleted_id in deleted_for
            ]
            message.save(update_fields=['deleted_for'])

    for group_message in GroupMessage.objects.all():
        body = group_message.body or ''
        updated_body = old_id_mention.sub(f'@{new_user_id}', body)
        if updated_body != body:
            group_message.body = updated_body
            group_message.save(update_fields=['body'])


def _user_id_was_used_by_another(user_id, user):
    return any(
        user_id in (profile.former_user_ids or [])
        for profile in UserProfile.objects.exclude(pk=user.pk)
    )


def update_userid(request):
    if request.method != 'POST':
        return JsonResponse(
            {'status': 'error', 'message': 'POST required.'},
            status=405,
        )
    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse(
            {'status': 'error', 'message': 'Please sign in again.'},
            status=401,
        )

    try:
        data = json.loads(request.body.decode('utf-8'))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse(
            {'status': 'error', 'message': 'Invalid request data.'},
            status=400,
        )

    new_user_id = data.get('new_user_id')
    if not isinstance(new_user_id, str):
        return JsonResponse(
            {'status': 'error', 'message': 'Enter a valid user ID.'},
            status=400,
        )
    new_user_id = new_user_id.strip()
    if not new_user_id or len(new_user_id) > 50:
        return JsonResponse(
            {'status': 'error', 'message': 'User ID must be between 1 and 50 characters.'},
            status=400,
        )

    user = UserProfile.objects.filter(user_id=user_id).first()
    if not user:
        return JsonResponse(
            {'status': 'error', 'message': 'User profile not found.'},
            status=404,
        )
    if new_user_id != user.user_id and UserProfile.objects.filter(
        user_id=new_user_id,
    ).exists():
        return JsonResponse(
            {'status': 'error', 'message': 'This user ID is already in use.'},
            status=400,
        )
    if new_user_id != user.user_id and _user_id_was_used_by_another(
        new_user_id,
        user,
    ):
        return JsonResponse(
            {'status': 'error', 'message': 'This user ID was previously used by another account.'},
            status=400,
        )

    old_user_id = user.user_id
    user.user_id = new_user_id
    user.save(update_fields=['user_id'])
    if old_user_id != new_user_id:
        _update_user_id_references(old_user_id, new_user_id, user)
        _activate_user_session(request, user, persistent=True)
    profile_picture_url = (
        user.profile_picture.url
        if user.profile_picture
        else '/static/TMimage1/dd.png'
    )
    return JsonResponse({
        'status': 'success',
        'old_user_id': old_user_id,
        'user_id': new_user_id,
        'profile_picture': profile_picture_url,
        'full_name': f'{user.first_name} {user.last_name}'.strip(),
    })


def update_password(request):
    if request.method != 'POST':
        return JsonResponse(
            {'status': 'error', 'message': 'POST required.'},
            status=405,
        )
    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse(
            {'status': 'error', 'message': 'Please sign in again.'},
            status=401,
        )

    try:
        data = json.loads(request.body.decode('utf-8'))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse(
            {'status': 'error', 'message': 'Invalid request data.'},
            status=400,
        )

    old_password = data.get('old_password')
    new_password = data.get('new_password')
    if not isinstance(old_password, str) or not isinstance(new_password, str):
        return JsonResponse(
            {'status': 'error', 'message': 'Enter your current and new password.'},
            status=400,
        )
    if len(new_password) < 8:
        return JsonResponse(
            {'status': 'error', 'message': 'New password must be at least 8 characters.'},
            status=400,
        )

    user = UserProfile.objects.filter(user_id=user_id).first()
    if not user:
        return JsonResponse(
            {'status': 'error', 'message': 'User profile not found.'},
            status=404,
        )
    if user.password != hash_password(old_password):
        return JsonResponse(
            {'status': 'error', 'message': 'Current password is incorrect.'},
            status=400,
        )

    user.password = hash_password(new_password)
    user.save(update_fields=['password'])
    PasswordChangeHistory.objects.create(user=user)
    return JsonResponse({'status': 'success'})


def edit_profile(request):
    user_id = request.session.get('user_id')
    if not user_id:
        return redirect('tm_enters')
        
    try:
        user = UserProfile.objects.get(user_id=user_id)
        
        if request.method == "POST":
            new_user_id = request.POST.get('user_id', user.user_id).strip()
            if not new_user_id or len(new_user_id) > 50:
                return JsonResponse({
                    'status': 'error',
                    'message': 'Username must be between 1 and 50 characters.',
                }, status=400)
            if UserProfile.objects.exclude(pk=user.pk).filter(user_id=new_user_id).exists():
                return JsonResponse({
                    'status': 'error',
                    'message': 'This username is already in use.',
                }, status=400)
            if new_user_id != user.user_id and _user_id_was_used_by_another(
                new_user_id,
                user,
            ):
                return JsonResponse({
                    'status': 'error',
                    'message': 'This username was previously used by another account.',
                }, status=400)

            old_user_id = user.user_id
            # 1. Text fields data capture aur assign karein
            user.user_id = new_user_id
            user.first_name = request.POST.get('first_name', '').strip()
            user.user_expectation = request.POST.get('bio', '').strip()
            user.location = request.POST.get('location', '').strip()
            
            # Birthday date parsing (agar empty ho toh None set karein)
            birthday_str = request.POST.get('birthday')
            if birthday_str:
                try:
                    user.birthday = datetime.strptime(birthday_str, '%Y-%m-%d').date()
                except ValueError:
                    user.birthday = None
            else:
                user.birthday = None

            raw_website_link = request.POST.get('website_link', '').strip()
            if raw_website_link:
                lower_link = raw_website_link.lower()
                if lower_link.startswith(('javascript:', 'data:', 'vbscript:')):
                    return JsonResponse({
                        'status': 'error',
                        'message': 'Please enter a valid web link starting with http:// or https://.',
                    }, status=400)
                if not lower_link.startswith(('http://', 'https://', 'mailto:', 'tel:')):
                    raw_website_link = 'https://' + raw_website_link.lstrip('/')
            user.website_link = raw_website_link
            user.social_handle = request.POST.get('social_handle', '').strip()
            
            # Email & Phone mapping (Model ke fields ke mutabiq)
            email = request.POST.get('email', '').strip()
            if not email:
                email = user.email_address or user.email or ''
            user.email = email
            user.email_address = email

            phone = request.POST.get('phone', '').strip()
            if not phone:
                phone = user.phone_number or user.phone or ''
            user.phone = phone
            user.phone_number = phone
            
            user.other_info = request.POST.get('other_info', '').strip()
            
            # 2. Profile Picture Upload Update Logic
            new_photo = request.FILES.get('profile_pic')
            profile_picture_changed = bool(new_photo)
            if new_photo:
                if user.profile_picture:
                    old_image = user.profile_picture
                    old_image.open('rb')
                    try:
                        history = DPHistory(user=user)
                        history.image.save(
                            os.path.basename(old_image.name),
                            ContentFile(old_image.read()),
                            save=True,
                        )
                    finally:
                        old_image.close()
                user.profile_picture = new_photo
                user.profile_pic = new_photo 
                
            # 3. MongoDB database mein save karein
            user.save()
            if old_user_id != new_user_id:
                _update_user_id_references(old_user_id, new_user_id, user)
                _activate_user_session(request, user, persistent=True)
            if profile_picture_changed:
                _notify_profile_picture_changed(user)

            profile_picture_url = (
                user.profile_picture.url
                if user.profile_picture
                else '/static/TMimage1/dd.png'
            )
            return JsonResponse({
                'status': 'success',
                'old_user_id': old_user_id,
                'user_id': user.user_id,
                'profile_picture': profile_picture_url,
                'full_name': f'{user.first_name} {user.last_name}'.strip(),
            })
            
        return render(request, 'core/TM Edit.html', {'user': user})
        
    except UserProfile.DoesNotExist:
        return redirect('tm_enters')

# 🟢 live_search view mein update karein
def live_search(request):
    query = request.GET.get('q', '').strip()
    results = []
    if query:
        users = UserProfile.objects.filter(
            Q(user_id__icontains=query) | Q(first_name__icontains=query)
        )[:10]
        for user in users:
            results.append({
                'user_id': user.user_id,
                'full_name': f"{user.first_name} {user.last_name}",
                'profile_picture': user.profile_picture.url if user.profile_picture else '/static/TMimage1/dd.png'
            })
    return JsonResponse({'results': results})

def search_users(request):
    # Ye function tab kaam aayega jab aap pura search result page dikhana chahein
    query = request.GET.get('q', '').strip()
    # ... logic same as live_search ...
    return JsonResponse({'results': result})

from django.shortcuts import render, redirect

def achievement_view(request):
    u_id = request.session.get('user_id')
    if not u_id: 
        return redirect('TM loading') 
    
    try:
        user_data = UserProfile.objects.get(user_id=u_id)
        all_posts = list(
            UserPost.objects.filter(author=user_data).order_by('-created_at')
        )
        recent_posts = all_posts[:7]
        recent_posts.reverse()
        like_data = [post.total_likes for post in recent_posts]
        view_data = [
            PostView.objects.filter(post=post).count()
            for post in recent_posts
        ]

        total_followers = follower_following.objects.filter(following_id=u_id).count()
        total_post_views = PostView.objects.filter(
            post__author=user_data,
        ).count()

        recent_stories = list(
            Story.objects.filter(author=user_data).order_by('-created_at')[:7]
        )
        recent_stories.reverse()
        story_labels = [
            f"S{index}"
            for index in range(1, len(recent_stories) + 1)
        ]
        story_view_data = [
            story.story_views.count()
            for story in recent_stories
        ]
        total_story_views = StoryView.objects.filter(
            story__author=user_data,
        ).count()
        reach_count = (
            total_post_views
            + total_story_views
            + (total_followers * 5)
        )

        context = {
            'user': user_data,
            'like_data': like_data,
            'post_labels': [
                f"P{index}"
                for index in range(1, len(recent_posts) + 1)
            ],
            'view_data': view_data,
            'reach_count': reach_count,
            'follower_count': total_followers,
            'story_labels': story_labels,
            'story_view_data': story_view_data,
        }
        
        return render(request, 'core/TM achivement.html', context)
        
    except Exception as e:
        print(f"Achievement Error: {e}")
        return redirect('TM loading')
    
def settings_view(request):
    return render(request, 'core/TM settings.html')
 
from django.shortcuts import render, redirect
from .models import UserProfile, UserPost, PostLike, PostShare, PostComment, follower_following
from django.db.models import Q
def your_activity_view(request):
    u_id = request.session.get('user_id')
    if not u_id: return redirect('TM loading')

    try:
        user_profile = UserProfile.objects.get(user_id=u_id)

        def get_data(query):
            try: return list(query)
            except Exception as e: 
                print(f"⚠️ Query Error: {e}")
                return []

        context = {
            'user': user_profile,
            'liked_activities': get_data(PostLike.objects.filter(user=user_profile).order_by('-created_at')),
            'comment_activities': get_data(PostComment.objects.filter(author=user_profile).order_by('-created_at')),
            'saved_activities': get_data(SavedPost.objects.filter(user=user_profile).order_by('-created_at')),
            'shared_activities': get_data(PostShare.objects.filter(shared_by=user_profile).order_by('-created_at')),
            'watch_history': get_data(UserPost.objects.filter(author=user_profile).order_by('-created_at')[:10]),
        }
        
        return render(request, 'core/TM your activity.html', context)
    except Exception as e:
        print(f"🔥 Activity View Error: {e}")
        return redirect('TM loading')

    except Exception as e:
        print(f"❌ Final Database Error: {e}")
        return redirect('tm_profile', u_id=u_id)

from django.shortcuts import render, redirect
from django.http import JsonResponse
from .models import UserProfile, follower_following

def privacy_view(request):
    u_id = request.session.get('user_id')
    if not u_id: 
        return redirect('tm_enters')
    
    # 1. Current User fetch karo
    user = UserProfile.objects.get(user_id=u_id)

    if request.method == 'POST':
        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
            visibility = request.POST.get('visibility')
            if visibility is not None:
                if visibility not in {'visible', 'invisible'}:
                    return JsonResponse(
                        {'status': 'error', 'message': 'Invalid visibility setting.'},
                        status=400,
                    )
                user.is_private = visibility == 'invisible'

            tfa = request.POST.get('tfa')
            if tfa is not None:
                if tfa not in {'on', 'off'}:
                    return JsonResponse(
                        {'status': 'error', 'message': 'Invalid security setting.'},
                        status=400,
                    )
                user.two_factor_auth = tfa == 'on'

            privacy_fields = {
                'who_can_comment': ('who_can_comment', 'comment'),
                'who_can_message': ('who_can_message',),
                'who_can_add_group': ('who_can_add_group',),
                'who_can_like': ('who_can_like',),
                'who_can_see_like': ('who_can_see_like',),
                'who_can_story': ('who_can_story', 'story'),
                'who_can_story_comment': ('who_can_story_comment',),
                'who_can_read': ('who_can_read',),
                'who_can_share': ('who_can_share',),
            }
            for field_name, input_names in privacy_fields.items():
                value = next(
                    (request.POST[name] for name in input_names if name in request.POST),
                    None,
                )
                if value is not None:
                    if value not in PRIVACY_CHOICES:
                        return JsonResponse(
                            {
                                'status': 'error',
                                'message': f'Invalid {field_name} setting.',
                            },
                            status=400,
                        )
                    setattr(user, field_name, value)

            # Custom users list save karein
            if 'custom_users' in request.POST:
                user.custom_privacy_users = request.POST['custom_users']
            
            user.save()
            if not user.is_private:
                pending_reqs = list(TrackRequest.objects.filter(target_id=user.user_id))
                for pending_req in pending_reqs:
                    follower_following.objects.get_or_create(
                        follower_id=pending_req.requester_id,
                        following_id=user.user_id,
                    )
                    _create_notification(
                        user_id=pending_req.requester_id,
                        display_id=user.user_id,
                        related_id=user.user_id,
                        notification_type='TRACK_ACCEPTED',
                        message='confirmed your track request! You can now view everything.',
                    )
                if pending_reqs:
                    TrackRequest.objects.filter(target_id=user.user_id).delete()
                    Notification.objects.filter(
                        user_id=user.user_id,
                        notification_type='TRACK_REQUEST',
                    ).delete()
            return JsonResponse({'status': 'success'})

    # 📸 FOLLOWERS FETCH LOGIC (Error Solved)
    # Pehle un users ki list nikaalo jo is user ko follow kar rahe hain
    follower_ids = follower_following.objects.filter(
        following_id=user.user_id
    ).values_list('follower_id', flat=True)

    # Ab un IDs ke zariye UserProfile se details (Pic, Name) fetch karo
    # Isse select_related wala 'follower' keyword error nahi aayega
    followers_profiles = UserProfile.objects.filter(user_id__in=follower_ids)

    return render(request, 'core/TM privacy mode.html', {
        'user': user,
        'followers': followers_profiles
    })


# 2. Two Factor Setup View
def two_factor_setup(request):
    u_id = request.session.get('user_id')
    if not u_id:
        return redirect('tm_enters')
    
    user = UserProfile.objects.get(user_id=u_id)
    
    if request.method == 'POST':
        q = request.POST.get('question_1')
        a = request.POST.get('answer_1')
        
        if q and a:
            # Save security question and answer
            user.security_question = q
            user.security_answer = a
            user.two_factor_auth = True  # ✅ Enable 2FA after setup
            user.save()
            
            # ✅ Redirect to privacy orbit page (2FA enabled)
            return redirect('privacy_orbit_view')
    
    return render(request, 'core/TM two factor.html', {'user': user})

# 🟢 2FA Verify View (Login ke time question check karega)
def two_factor_verify_view(request):
    # Temp session se user ID uthayenge
    temp_user_id = request.session.get('temp_login_user')
    if not temp_user_id:
        return redirect('tm_enters')
    
    user = UserProfile.objects.get(user_id=temp_user_id)

    if request.method == 'POST':
        answer = request.POST.get('answer', '').strip()
        if not user.security_question or not user.security_answer:
            return JsonResponse({
                'status': 'error',
                'message': 'Two-factor security question is not configured. Contact support.',
            }, status=400)
        if not answer or answer.casefold() != user.security_answer.casefold():
            return JsonResponse({'status': 'error', 'message': 'Incorrect answer! Try again'})

        device_info = request.META.get('HTTP_USER_AGENT', 'Unknown Device')[:255]
        approval_request = LoginApprovalRequest.objects.create(
            user=user,
            device_info=device_info,
            expires_at=timezone.now() + timedelta(minutes=10),
        )
        request.session['login_approval_request_id'] = str(approval_request.id)
        request.session['pending_approval_user'] = temp_user_id
        request.session['login_device'] = device_info
        Notification.objects.create(
            user_id=user.user_id,
            display_id=user.user_id,
            sender_id=str(approval_request.id),
            notification_type='LOGIN_APPROVAL',
            message=f'Login approval requested from this device: {device_info}',
            is_read=False,
        )
        return JsonResponse({
            'status': 'waiting_approval',
            'url': '/device_waiting/',
        })
    
    # 🟢 Render page with or without question
    return render(request, 'core/TM one step of security.html', {
        'user': user,
        'security_question': user.security_question if user.security_question else 'Enter your ID to verify'
    })

# 🟢 Device Waiting View (Owner ko dikhayein ki koi unki ID access kar raha hai)
def device_waiting_view(request):
    request_id = request.session.get('login_approval_request_id')
    if not request_id:
        return redirect('tm_enters')

    return render(request, 'core/TM waiting.html')


def login_approval_view(request, request_id):
    viewer_id = request.session.get('user_id')
    if not viewer_id:
        return redirect('tm_enters')

    try:
        object_id = ObjectId(str(request_id))
    except (InvalidId, TypeError, ValueError):
        return JsonResponse({'status': 'error', 'message': 'Login request not found.'}, status=404)

    approval_request = LoginApprovalRequest.objects.filter(id=object_id).first()
    if not approval_request:
        return JsonResponse({'status': 'error', 'message': 'Login request not found.'}, status=404)
    if approval_request.user.user_id != viewer_id:
        return JsonResponse({'status': 'error', 'message': 'You cannot review this login request.'}, status=403)
    if approval_request.status == 'pending' and approval_request.expires_at <= timezone.now():
        approval_request.status = 'expired'
        approval_request.save(update_fields=['status'])

    if request.method == 'POST':
        if approval_request.status != 'pending':
            return JsonResponse({
                'status': approval_request.status,
                'message': 'This login request is no longer pending.',
            }, status=409)
        if approval_request.expires_at <= timezone.now():
            approval_request.status = 'expired'
            approval_request.save(update_fields=['status'])
            return JsonResponse({'status': 'expired'}, status=410)

        action = request.POST.get('action')
        if action not in {'approve', 'deny'}:
            return JsonResponse({'status': 'error', 'message': 'Invalid action.'}, status=400)
        approval_request.status = 'approved' if action == 'approve' else 'denied'
        approval_request.responded_at = timezone.now()
        approval_request.save(update_fields=['status', 'responded_at'])
        return JsonResponse({'status': approval_request.status})

    return render(request, 'core/TM login approval.html', {
        'approval_request': approval_request,
    })


def login_approval_status(request):
    request_id = request.session.get('login_approval_request_id')
    pending_user_id = request.session.get('pending_approval_user')
    if not request_id or not pending_user_id:
        return JsonResponse({'status': 'error', 'message': 'No pending login request.'}, status=400)

    try:
        approval_request = LoginApprovalRequest.objects.get(id=ObjectId(str(request_id)))
    except (LoginApprovalRequest.DoesNotExist, InvalidId, TypeError, ValueError):
        return JsonResponse({'status': 'error', 'message': 'Login request not found.'}, status=404)

    if approval_request.user.user_id != pending_user_id:
        return JsonResponse({'status': 'error', 'message': 'Invalid login request.'}, status=403)
    if approval_request.status == 'pending' and approval_request.expires_at <= timezone.now():
        approval_request.status = 'expired'
        approval_request.save(update_fields=['status'])

    if approval_request.status == 'approved':
        _activate_user_session(request, approval_request.user, persistent=True)
        for key in (
            'login_approval_request_id',
            'pending_approval_user',
            'temp_login_user',
            'login_device',
            'login_attempt_time',
        ):
            request.session.pop(key, None)
        return JsonResponse({'status': 'approved', 'url': '/tm_feed_area/'})

    if approval_request.status in {'denied', 'expired'}:
        for key in (
            'login_approval_request_id',
            'pending_approval_user',
            'temp_login_user',
            'login_device',
            'login_attempt_time',
        ):
            request.session.pop(key, None)
    return JsonResponse({'status': approval_request.status})


import json
from django.shortcuts import render, redirect
from django.http import JsonResponse
from .models import UserProfile
from django.views.decorators.csrf import csrf_exempt

# 🟢 1. Talk Lock Settings View (Sirf Lock handle karega)
def privacy_orbit_view(request):
    u_id = request.session.get('user_id')
    if not u_id: return redirect('TM loading')
    
    user = UserProfile.objects.get(user_id=u_id)

    if request.method == 'POST':
        lock_type = request.POST.get('lock_type') # 'pin', 'pattern', or 'none'
        lock_val = request.POST.get('lock_value')

        if lock_type == 'none':
            user.chat_lock_type = 'unlocked'
            user.chat_lock_value = None
        else:
            user.chat_lock_type = lock_type
            user.chat_lock_value = lock_val
        
        user.save()
        return JsonResponse({'status': 'success', 'message': 'Orbit Lock Updated'})
                
    return render(request, 'core/TM talk dome privacy.html', {'user': user})

# 🟢 2. Verify Lock View (Jab user chat par click kare)
import json
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from .models import UserProfile

@csrf_exempt
def verify_chat_lock(request):
    u_id = request.session.get('user_id')
    if not u_id:
        return JsonResponse({'status': 'error'}, status=401)
        
    user = UserProfile.objects.get(user_id=u_id)
    
    # Check if lock is disabled in settings
    if (user.chat_lock_type or 'unlocked') == 'unlocked' or not user.chat_lock_value:
        return JsonResponse({'is_protected': False})

    if request.method == 'POST':
        data = json.loads(request.body)
        entered_val = data.get('entered_value')
        
        # Har baar database se match karega
        if user.chat_lock_value == entered_val:
            return JsonResponse({'status': 'unlocked'})
        else:
            return JsonResponse({'status': 'locked', 'message': 'Incorrect Orbit Key'})
    
    # GET request par hamesha batayega ki protection ON hai
    return JsonResponse({
        'is_protected': True, 
        'lock_type': user.chat_lock_type
    })
    
    # GET request par check karega ki kya is session mein pehle unlock ho chuka hai?
    is_session_unlocked = request.session.get('chat_unlocked', False)
    return JsonResponse({
        'is_protected': not is_session_unlocked,
        'lock_type': user.chat_lock_type
    })

from django.shortcuts import render, redirect
from django.http import JsonResponse
from .models import UserProfile, Message
from django.db.models import Q
import json

def send_profile_page(request):
    u_id = request.session.get('user_id')
    if not u_id:
        return redirect('tm_enters')

    me = UserProfile.objects.filter(user_id=u_id).first()
    if not me:
        return redirect('tm_enters')

    query = (request.GET.get('q') or '').strip()
    if query:
        blocked_ids = _blocked_user_ids_for(me)
        raw_users = list(
            UserProfile.objects.filter(
                Q(user_id__icontains=query) | Q(first_name__icontains=query) | Q(last_name__icontains=query)
            ).exclude(user_id=u_id)[:50]
        )
        users = [u for u in raw_users if u.user_id not in blocked_ids]
    else:
        users = _get_moon_mates_for_user(me, limit=50, include_public_fallback=True)

    target_profile_url = (request.GET.get('target_url') or '').strip() or f'/tm_profile/{u_id}/'

    return render(request, 'core/TM_send_profile.html', {
        'users': users,
        'my_groups': _get_user_groups_for_share(me),
        'target_url': target_profile_url
    })


@csrf_exempt
def api_send_profile_link(request):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'POST method required.'}, status=405)

    u_id = request.session.get('user_id')
    if not u_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)

    try:
        data = json.loads(request.body.decode('utf-8'))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'status': 'error', 'message': 'Invalid share payload.'}, status=400)

    receiver_id = str(data.get('receiver_id') or '').strip()
    group_id = str(data.get('group_id') or '').strip()
    if not receiver_id and not group_id:
        return JsonResponse({'status': 'error', 'message': 'Recipient or group is required.'}, status=400)

    me = UserProfile.objects.filter(user_id=u_id).first()
    if not me:
        return JsonResponse({'status': 'error', 'message': 'Recipient not found.'}, status=404)

    profile_user_id = str(data.get('profile_user_id') or '').strip()
    link = str(data.get('link') or '').strip()
    if not profile_user_id and link:
        match = re.search(
            r'/tm_profile/([^/?]+)|[?&]u_id=([^&\s]+)',
            link,
        )
        raw_profile_id = next(
            (value for value in match.groups() if value),
            None,
        ) if match else None
        if raw_profile_id:
            profile_user_id = unquote(raw_profile_id).strip()

    if not profile_user_id:
        return JsonResponse({'status': 'error', 'message': 'Invalid profile share.'}, status=400)

    shared_profile = UserProfile.objects.filter(user_id=profile_user_id).first()
    if not shared_profile:
        return JsonResponse({'status': 'error', 'message': 'Profile not found.'}, status=404)

    if group_id:
        try:
            group_oid = ObjectId(group_id)
        except (InvalidId, TypeError, ValueError):
            return JsonResponse({'status': 'error', 'message': 'Group not found.'}, status=404)
        group = Group.objects.filter(pk=group_oid).first()
        if not group:
            return JsonResponse({'status': 'error', 'message': 'Group not found.'}, status=404)
        if not group.members.filter(user_id=u_id).exists():
            return JsonResponse({'status': 'error', 'message': 'You are not a member of this group.'}, status=403)
        GroupMessage.objects.create(
            group=group,
            sender=me,
            body=f"moon-profile:{shared_profile.user_id}",
        )
        if shared_profile.user_id != me.user_id:
            try:
                Notification.objects.create(
                    user_id=shared_profile.user_id,
                    display_id=me.user_id,
                    sender_id=shared_profile.user_id,
                    notification_type='PROFILE_SHARE',
                    message=f'shared your profile in {group.name}.',
                    is_read=False,
                )
            except Exception as notif_err:
                print("PROFILE GROUP SHARE NOTIF WARN:", notif_err)
        return JsonResponse({
            'status': 'success',
            'group_id': str(group.id),
            'group_name': group.name,
            'shared_user_id': shared_profile.user_id,
            'chat_url': f'/group_chat/{group.id}/',
            'message': f'Shared in {group.name}',
        })

    partner = UserProfile.objects.filter(user_id=receiver_id).first()
    if not partner:
        return JsonResponse({'status': 'error', 'message': 'Recipient not found.'}, status=404)

    if not _can_message_user(me, partner):
        return JsonResponse(
            {'status': 'error', 'message': 'Messaging is unavailable for this recipient.'},
            status=403,
        )

    Message.objects.create(
        sender=me,
        receiver=partner,
        body=f"moon-profile:{shared_profile.user_id}"
    )
    if shared_profile.user_id != me.user_id:
        try:
            Notification.objects.create(
                user_id=shared_profile.user_id,
                display_id=me.user_id,
                sender_id=shared_profile.user_id,
                notification_type='PROFILE_SHARE',
                message=f'shared your profile with @{partner.user_id}.',
                is_read=False,
            )
        except Exception as notif_err:
            print("PROFILE SHARE NOTIF WARN:", notif_err)
    return JsonResponse({
        'status': 'success',
        'receiver_id': partner.user_id,
        'shared_user_id': shared_profile.user_id,
        'chat_url': f'/personal_chat/{partner.user_id}/',
        'message': f'Shared with @{partner.user_id}',
    })


def share_moon_mates_api(request):
    u_id = request.session.get('user_id')
    if not u_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
    me = UserProfile.objects.filter(user_id=u_id).first()
    if not me:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)

    query = (request.GET.get('q') or '').strip()
    if query:
        blocked_ids = _blocked_user_ids_for(me)
        following_set = set(
            follower_following.objects.filter(follower_id=u_id).values_list('following_id', flat=True)
        )
        follower_set = set(
            follower_following.objects.filter(following_id=u_id).values_list('follower_id', flat=True)
        )
        raw_matches = list(
            UserProfile.objects.filter(
                Q(user_id__icontains=query) | Q(first_name__icontains=query) | Q(last_name__icontains=query)
            ).exclude(user_id=u_id)[:40]
        )
        candidates = []
        for prof in raw_matches:
            if prof.user_id in blocked_ids:
                continue
            msg_setting = getattr(prof, 'who_can_message', 'all_over')
            if msg_setting == 'no_one' or msg_setting not in PRIVACY_CHOICES:
                continue
            if msg_setting == 'trackers' and not (prof.user_id in following_set and prof.user_id in follower_set):
                continue
            if prof.user_id in following_set and prof.user_id in follower_set:
                prof.mate_relation = 'Moon Mate'
            elif prof.user_id in following_set:
                prof.mate_relation = 'Tracking'
            elif prof.user_id in follower_set:
                prof.mate_relation = 'Tracker'
            else:
                prof.mate_relation = 'Moon User'
            candidates.append(prof)
    else:
        candidates = _get_moon_mates_for_user(me, limit=50, include_public_fallback=True)

    mates = []
    for prof in candidates:
        pic_url = '/static/TMimage1/dd.png'
        if getattr(prof, 'profile_picture', None):
            try:
                pic_url = prof.profile_picture.url
            except Exception:
                pic_url = '/static/TMimage1/dd.png'
        full_name = f"{getattr(prof, 'first_name', '') or ''} {getattr(prof, 'last_name', '') or ''}".strip()
        mates.append({
            'user_id': prof.user_id,
            'full_name': full_name,
            'profile_picture': pic_url,
            'relation': getattr(prof, 'mate_relation', 'Moon Mate'),
        })
    groups = []
    for gp in _get_user_groups_for_share(me):
        gp_name = (getattr(gp, 'name', '') or 'Group Chat').strip()
        if query and query.lower() not in gp_name.lower():
            continue
        dp_url = '/static/TMimage1/gpdef.png'
        if getattr(gp, 'dp', None):
            try:
                dp_url = gp.dp.url
            except Exception:
                dp_url = '/static/TMimage1/gpdef.png'
        groups.append({
            'id': str(gp.id),
            'name': gp_name,
            'dp': dp_url,
        })
    return JsonResponse({'status': 'success', 'mates': mates, 'groups': groups})

from django.shortcuts import render, redirect
from django.http import JsonResponse
from .models import UserProfile, MoonHelpRequest
import json

def help_view(request):
    u_id = request.session.get('user_id')
    if not u_id: return redirect('tm_enters')
    
    user = UserProfile.objects.get(user_id=u_id)

    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            title = data.get('title')
            issue = data.get('issue')

            # Database mein save karein
            MoonHelpRequest.objects.create(
                user=user,
                title=title,
                issue_description=issue
            )

            return JsonResponse({
                'status': 'success', 
                'message': 'Your signal has been received by the Moon Base! 🌙✨'
            })
        except Exception as e:
            return JsonResponse({'status': 'error', 'message': str(e)})

    return render(request, 'core/TM help.html', {'user': user})

def about_view(request):
    return render(request, 'core/TM about us.html')

from django.shortcuts import render, get_object_or_404
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.utils import timezone
import json
from django.shortcuts import render
from .models import UserProfile
@csrf_exempt
def handle_account_view(request):
    if request.method == 'POST':
        action = request.POST.get('action_type')
        u_id = (request.POST.get('username') or '').strip()
        pas = request.POST.get('password')

        if action == 'create':
            existing_user = UserProfile.objects.filter(user_id=u_id).first()

            if existing_user:
                if existing_user.password == hash_password(pas) or existing_user.password == pas:
                    if existing_user.two_factor_auth:
                        request.session['temp_login_user'] = existing_user.user_id
                        request.session['login_attempt_time'] = str(timezone.now())
                        return JsonResponse({
                            'status': '2fa_required',
                            'url': '/two_factor_verify/'
                        })
                    _activate_user_session(request, existing_user, persistent=True)
                    pic_url = existing_user.profile_picture.url if existing_user.profile_picture else ''
                    return JsonResponse({
                        'status': 'success',
                        'url': '/tm_feed_area/',
                        'profile_picture': pic_url,
                        'user_id': existing_user.user_id,
                        'full_name': f'{existing_user.first_name} {existing_user.last_name}'.strip(),
                    })
                else:
                    return JsonResponse({'status': 'error', 'message': 'Sorry, Invalid Identity'})

            if not (u_id.islower() or u_id.isupper()):
                return JsonResponse({'status': 'error', 'message': 'Use only caps or small!'})

            if u_id.isalpha():
                return JsonResponse({'status': 'error', 'message': 'Identity must have a number or special character!'})

            first_name = (request.POST.get('first_name') or '').strip()
            last_name = (request.POST.get('last_name') or '').strip()

            new_user = UserProfile.objects.create(
                user_id=u_id,
                password=hash_password(pas),
                first_name=first_name,
                last_name=last_name,
            )
            _activate_user_session(request, new_user, persistent=True)
            pic_url = new_user.profile_picture.url if new_user.profile_picture else ''
            return JsonResponse({
                'status': 'success',
                'url': '/tm_feed_area/',
                'profile_picture': pic_url,
                'user_id': new_user.user_id,
                'full_name': f'{new_user.first_name} {new_user.last_name}'.strip(),
            })

        elif action == 'login':
            try:
                user = UserProfile.objects.get(user_id=u_id)
                if user.password == hash_password(pas) or user.password == pas:
                    if user.two_factor_auth:
                        request.session['temp_login_user'] = user.user_id
                        request.session['login_attempt_time'] = str(timezone.now())
                        return JsonResponse({
                            'status': '2fa_required',
                            'url': '/two_factor_verify/'
                        })
                    _activate_user_session(request, user, persistent=True)
                    pic_url = user.profile_picture.url if user.profile_picture else ''
                    return JsonResponse({
                        'status': 'success',
                        'url': '/tm_feed_area/',
                        'profile_picture': pic_url,
                        'user_id': user.user_id,
                        'full_name': f'{user.first_name} {user.last_name}'.strip(),
                    })
                else:
                    return JsonResponse({'status': 'error', 'message': 'Sorry, Invalid Identity'})
            except UserProfile.DoesNotExist:
                return JsonResponse({'status': 'error', 'message': 'Sorry, Invalid Identity'})

    return render(request, 'core/TM add more.html')

def sync_saved_accounts_view(request):
    if request.method != 'POST':
        return JsonResponse(
            {'status': 'error', 'message': 'POST required.'},
            status=405,
        )
    try:
        data = json.loads(request.body.decode('utf-8'))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse(
            {'status': 'error', 'message': 'Invalid request data.'},
            status=400,
        )
    user_ids = data.get('user_ids')
    if not isinstance(user_ids, list) or len(user_ids) > 50:
        return JsonResponse(
            {'status': 'error', 'message': 'Invalid saved account list.'},
            status=400,
        )

    requested_ids = {
        submitted_id.strip()[:50]
        for submitted_id in user_ids
        if isinstance(submitted_id, str) and submitted_id.strip()
    }
    profiles = list(UserProfile.objects.filter(user_id__in=requested_ids))
    found_ids = {profile.user_id for profile in profiles}
    aliases_to_resolve = requested_ids - found_ids
    for profile in UserProfile.objects.all():
        if aliases_to_resolve.intersection(profile.former_user_ids or []):
            profiles.append(profile)
            aliases_to_resolve.difference_update(profile.former_user_ids or [])

    profile_by_requested_id = {}
    for profile in profiles:
        profile_by_requested_id[profile.user_id] = profile
        for former_user_id in profile.former_user_ids or []:
            if former_user_id in requested_ids:
                profile_by_requested_id[former_user_id] = profile

    synced_accounts = []
    for submitted_id in user_ids:
        if not isinstance(submitted_id, str) or not submitted_id.strip():
            continue
        submitted_id = submitted_id.strip()[:50]
        profile = profile_by_requested_id.get(submitted_id)
        if not profile:
            continue
        profile_picture_url = (
            profile.profile_picture.url
            if profile.profile_picture
            else '/static/TMimage1/dd.png'
        )
        synced_accounts.append({
            'previous_user_id': submitted_id,
            'user_id': profile.user_id,
            'full_name': f'{profile.first_name} {profile.last_name}'.strip(),
            'profile_picture': profile_picture_url,
        })
    return JsonResponse({'status': 'success', 'accounts': synced_accounts})


# 🟢 Direct Account Switch View
@csrf_exempt
def switch_account_view(request):
    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            target_user_id = data.get('user_id')
            user = UserProfile.objects.filter(user_id=target_user_id).first()
            if not user:
                user = next(
                    (
                        candidate
                        for candidate in UserProfile.objects.all()
                        if target_user_id in (candidate.former_user_ids or [])
                    ),
                    None,
                )
            if not user:
                return JsonResponse(
                    {'status': 'error', 'message': 'Account not found.'},
                    status=404,
                )
            _activate_user_session(request, user, persistent=True)
            return JsonResponse({
                'status': 'success',
                'url': '/tm_feed_area/',
                'user_id': user.user_id,
                'full_name': f'{user.first_name} {user.last_name}'.strip(),
                'profile_picture': (
                    user.profile_picture.url
                    if user.profile_picture
                    else '/static/TMimage1/dd.png'
                ),
            })
        except Exception as e:
            return JsonResponse({'status': 'error', 'message': str(e)}, status=500)
    return JsonResponse({'status': 'error', 'message': 'Invalid request.'}, status=400)

#for footer

from django.shortcuts import render, get_object_or_404
from .models import UserProfile, UserPost, follower_following

def watch_view(request):
    u_id = request.session.get('user_id')
    if not u_id:
        return redirect('tm_enters')
    me = UserProfile.objects.filter(user_id=u_id).first()
    if not me:
        return redirect('tm_enters')
    
    access_cache = {}
    video_posts = [
        post for post in UserPost.objects.filter(
            media_type='video',
        ).select_related('author').order_by('-created_at')
        if _can_access_owner_setting(me, post.author, 'who_can_read', cache=access_cache)
    ]
    if request.session.get('watch_post_order_user') != u_id:
        request.session.pop('watch_post_order', None)
    video_posts = _shuffle_revisited_items(
        video_posts,
        request,
        'watch_post_order',
        u_id,
    )
    for post in video_posts:
        post.can_view_likes = _can_access_owner_setting(
            me,
            post.author,
            'who_can_see_like',
            cache=access_cache,
        )
        post.can_comment = _can_access_owner_setting(
            me,
            post.author,
            'who_can_comment',
            cache=access_cache,
        )
        post.can_like = _can_access_owner_setting(
            me,
            post.author,
            'who_can_like',
            cache=access_cache,
        )
        post.can_share = _can_access_owner_setting(
            me,
            post.author,
            'who_can_share',
            cache=access_cache,
        )

    # Moon Mates and Groups list for sharing sheet
    my_friends = _get_moon_mates_for_user(me, limit=60, include_public_fallback=False) if me else []
    my_groups = _get_user_groups_for_share(me) if me else []

    # Liked Post IDs (batched)
    user_liked_post_ids = []
    if me and hasattr(me, 'liked_posts'):
        try:
            user_liked_post_ids = [str(pid) for pid in me.liked_posts.values_list('id', flat=True)]
        except Exception:
            for p in video_posts:
                if p.likes.filter(pk=me.pk).exists():
                    user_liked_post_ids.append(str(p.id))

    context = {
        'me': me,
        'video_posts': video_posts,
        'my_friends': my_friends,
        'my_groups': my_groups,
        'user_liked_post_ids': user_liked_post_ids,
    }
    response = render(request, 'core/TM watch.html', context)
    response['Cache-Control'] = 'private, no-store'
    return response

def join_radio_session(request):
    user_id = request.session.get('user_id')
    if not user_id:
        return redirect('tm_enters')
    me = UserProfile.objects.filter(user_id=user_id).first()
    if not me:
        return redirect('tm_enters')

    payload = _build_join_radio_session_payload(me)
    response = render(request, 'core/TM join radio session.html', {
        'user': me,
        'me_avatar': _avatar_url_for_profile(me),
        'is_private_account': bool(getattr(me, 'is_private', False)),
        'voice_recordings': payload['voice_recordings'],
        'live_rooms': payload['live_rooms'],
        'voice_recordings_json': json.dumps(payload['voice_recordings']),
        'live_rooms_json': json.dumps(payload['live_rooms']),
    })
    response['Cache-Control'] = 'private, no-store'
    return response


def join_radio_session_feed_api(request):
    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
    me = UserProfile.objects.filter(user_id=user_id).first()
    if not me:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)
    return JsonResponse({'status': 'success', **_build_join_radio_session_payload(me)})


@require_POST
def voice_recording_status_api(request):
    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
    me = UserProfile.objects.filter(user_id=user_id).first()
    if not me:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)

    payload = {}
    if request.content_type and 'application/json' in request.content_type:
        try:
            payload = json.loads(request.body.decode('utf-8') or '{}')
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({'status': 'error', 'message': 'Invalid payload.'}, status=400)
    else:
        payload = request.POST

    action = str(payload.get('action') or 'heartbeat').strip().lower()
    recording_id = str(payload.get('recording_id') or '').strip()
    title = str(payload.get('title') or '').strip()
    now = timezone.now()

    if action == 'start':
        for old in ActiveVoiceRecording.objects.filter(user=me, status=ActiveVoiceRecording.STATUS_RECORDING):
            old.status = ActiveVoiceRecording.STATUS_STOPPED
            old.save(update_fields=['status'])
        rec = ActiveVoiceRecording.objects.create(
            user=me,
            title=title[:120] or f"@{me.user_id}'s Voice Recording",
            status=ActiveVoiceRecording.STATUS_RECORDING,
            started_at=now,
            last_ping_at=now,
        )
        return JsonResponse({
            'status': 'success',
            'recording_id': str(rec.id),
            'is_public': not bool(getattr(me, 'is_private', False)),
        })

    if action == 'stop':
        for active in ActiveVoiceRecording.objects.filter(user=me, status=ActiveVoiceRecording.STATUS_RECORDING):
            active.status = ActiveVoiceRecording.STATUS_STOPPED
            active.last_ping_at = now
            active.save(update_fields=['status', 'last_ping_at'])
        return JsonResponse({'status': 'success', 'recording_id': ''})

    # Default: heartbeat
    rec = None
    if recording_id:
        try:
            rec = ActiveVoiceRecording.objects.filter(
                pk=ObjectId(recording_id),
                user=me,
                status=ActiveVoiceRecording.STATUS_RECORDING,
            ).select_related('room').first()
        except (InvalidId, TypeError, ValueError):
            rec = None
    if rec is None:
        rec = ActiveVoiceRecording.objects.filter(
            user=me,
            status=ActiveVoiceRecording.STATUS_RECORDING,
        ).select_related('room').order_by('-started_at').first()

    if rec is None:
        return JsonResponse({'status': 'success', 'recording_id': '', 'joined_room_id': '', 'joiner_count': 0})

    rec.last_ping_at = now
    rec.save(update_fields=['last_ping_at'])

    joined_room_id = ''
    joiner_count = 0
    latest_joiner = ''
    if rec.room and rec.room.status == LiveRadioRoom.STATUS_LIVE:
        joined_room_id = str(rec.room.id)
        others = [
            p for p in LiveRadioParticipant.objects.filter(
                room=rec.room,
                state=LiveRadioParticipant.STATE_JOINED,
            ).select_related('user').order_by('-joined_at')
            if p.user.user_id != me.user_id
        ]
        joiner_count = len(others)
        if others:
            latest_joiner = others[0].user.user_id

    return JsonResponse({
        'status': 'success',
        'recording_id': str(rec.id),
        'joined_room_id': joined_room_id,
        'joiner_count': joiner_count,
        'latest_joiner': latest_joiner,
    })


@require_POST
def join_voice_recording_api(request, rec_id):
    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
    me = UserProfile.objects.filter(user_id=user_id).first()
    if not me:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)

    try:
        rec_oid = ObjectId(str(rec_id))
    except (InvalidId, TypeError, ValueError) as error:
        raise Http404('Voice recording session not found.') from error

    rec = get_object_or_404(
        ActiveVoiceRecording.objects.select_related('user', 'room'),
        pk=rec_oid,
    )
    if getattr(rec.user, 'is_private', False) and rec.user.user_id != me.user_id:
        return JsonResponse({'status': 'error', 'message': 'This account is private.'}, status=403)
    if not _can_join_public_radio_or_voice(me, rec.user, rec.room):
        return JsonResponse({'status': 'blocked', 'blocked': True, 'message': 'You cannot join this voice recording.'}, status=403)

    room = rec.room
    if room is None or room.status != LiveRadioRoom.STATUS_LIVE:
        if rec.status != ActiveVoiceRecording.STATUS_RECORDING:
            return JsonResponse({'status': 'error', 'message': 'This voice recording has already finished.'}, status=400)
        room = LiveRadioRoom.objects.create(
            host=rec.user,
            title=(rec.title or f"@{rec.user.user_id}'s Voice Session")[:120],
            description='Joined from active public voice recording',
            status=LiveRadioRoom.STATUS_LIVE,
            blocked_user_ids=[],
        )
        LiveRadioParticipant.objects.create(
            room=room,
            user=rec.user,
            state=LiveRadioParticipant.STATE_JOINED,
        )
        LiveRadioSegment.objects.create(
            room=room,
            speaker=rec.user,
            seq=1,
            segment_type=LiveRadioSegment.TYPE_SYSTEM,
            message_text=f"@{rec.user.user_id}'s public voice session opened for participants.",
        )
        rec.room = room
        rec.save(update_fields=['room'])

    participant = LiveRadioParticipant.objects.filter(room=room, user=me).first()
    was_joined = participant is not None and participant.state == LiveRadioParticipant.STATE_JOINED
    if participant is None:
        LiveRadioParticipant.objects.create(
            room=room,
            user=me,
            state=LiveRadioParticipant.STATE_JOINED,
            last_seen_at=timezone.now(),
        )
    else:
        participant.state = LiveRadioParticipant.STATE_JOINED
        participant.last_seen_at = timezone.now()
        participant.save(update_fields=['state', 'last_seen_at'])

    if not was_joined and me.user_id != room.host.user_id:
        last_seg = LiveRadioSegment.objects.filter(room=room).order_by('-seq').first()
        next_seq = (last_seg.seq + 1) if last_seg else 1
        LiveRadioSegment.objects.create(
            room=room,
            speaker=me,
            seq=next_seq,
            segment_type=LiveRadioSegment.TYPE_SYSTEM,
            message_text=f'@{me.user_id} joined the live voice session.',
        )

    return JsonResponse({
        'status': 'success',
        'room_id': str(room.id),
        'redirect_url': f'/radio/?room={room.id}',
    })


def speeker_view(request):
    return render(request, 'core/TM voice.html')
def save_voice_note(request):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'POST required.'}, status=405)

    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Please sign in again.'}, status=401)

    audio_data = request.FILES.get('audio')
    if not audio_data:
        return JsonResponse({'status': 'error', 'message': 'Audio recording is missing.'}, status=400)

    ext = os.path.splitext(audio_data.name or '')[1].lower()
    ctype = (getattr(audio_data, 'content_type', '') or '').lower()
    if not ctype.startswith('audio/') and ext not in {'.m4a', '.webm', '.ogg', '.mp3', '.wav', '.aac'}:
        return JsonResponse({'status': 'error', 'message': 'Unsupported audio file.'}, status=400)

    user_profile = UserProfile.objects.filter(user_id=user_id).first()
    if not user_profile:
        return JsonResponse({'status': 'error', 'message': 'User profile not found.'}, status=404)

    voice_note = VoiceNote.objects.create(
        user=user_profile,
        audio_file=audio_data,
    )

    recording_id = (request.POST.get('recording_id') or '').strip()
    active_rec = None
    if recording_id:
        try:
            active_rec = ActiveVoiceRecording.objects.filter(
                pk=ObjectId(recording_id),
                user=user_profile,
            ).select_related('room').first()
        except (InvalidId, TypeError, ValueError):
            active_rec = None
    if active_rec is None:
        active_rec = ActiveVoiceRecording.objects.filter(
            user=user_profile,
            status=ActiveVoiceRecording.STATUS_RECORDING,
        ).select_related('room').order_by('-started_at').first()

    linked_room_id = ''
    if active_rec is not None:
        active_rec.status = ActiveVoiceRecording.STATUS_FINISHED
        active_rec.last_ping_at = timezone.now()
        active_rec.save(update_fields=['status', 'last_ping_at'])
        if active_rec.room and active_rec.room.status == LiveRadioRoom.STATUS_LIVE:
            linked_room_id = str(active_rec.room.id)
            last_seg = LiveRadioSegment.objects.filter(room=active_rec.room).order_by('-seq').first()
            next_seq = (last_seg.seq + 1) if last_seg else 1
            try:
                dur = float(request.POST.get('duration', 0) or 0)
            except ValueError:
                dur = 0.0
            LiveRadioSegment.objects.create(
                room=active_rec.room,
                speaker=user_profile,
                seq=next_seq,
                segment_type=LiveRadioSegment.TYPE_AUDIO,
                audio_file=voice_note.audio_file.name,
                duration_seconds=max(0.0, dur),
            )

    return JsonResponse({
        'status': 'success',
        'voice_id': str(voice_note.id),
        'room_id': linked_room_id,
    })

def _get_voice_note_by_id(voice_id):
    try:
        oid = ObjectId(str(voice_id))
    except (InvalidId, TypeError, ValueError):
        return None
    return VoiceNote.objects.select_related('user').filter(pk=oid).first()


def _serialize_voice_comment(comment):
    audio_url = ''
    if getattr(comment, 'audio_file', None) and getattr(comment.audio_file, 'name', None):
        try:
            audio_url = comment.audio_file.url
        except Exception:
            audio_url = ''
    avatar_url = _avatar_url_for_profile(getattr(comment, 'user', None))
    created = getattr(comment, 'created_at', None)
    return {
        'id': str(getattr(comment, 'id', '')),
        'user': getattr(getattr(comment, 'user', None), 'user_id', 'moon_user'),
        'avatar': avatar_url,
        'audio_url': audio_url,
        'text': getattr(comment, 'text', '') or '',
        'duration_seconds': float(getattr(comment, 'duration_seconds', 0.0) or 0.0),
        'time_ago': _format_relative_time_ago(created) if created else 'Just now',
    }


def voice_search_view(request):
    user_id = request.session.get('user_id')
    if not user_id:
        return redirect('tm_enters')

    user = UserProfile.objects.filter(user_id=user_id).first()
    if not user:
        return redirect('tm_enters')

    access_cache = {}
    voices = [
        voice
        for voice in VoiceNote.objects.select_related('user').all()
        if _can_access_owner_setting(user, voice.user, 'who_can_read', cache=access_cache)
    ]
    if request.session.get('voice_note_order_user') != user_id:
        request.session.pop('voice_note_order', None)
    voices = _shuffle_revisited_items(
        voices,
        request,
        'voice_note_order',
        user_id,
    )

    valid_oids = []
    for voice in voices:
        try:
            valid_oids.append(ObjectId(str(voice.id)))
        except (InvalidId, TypeError, ValueError):
            pass

    like_counts = {}
    liked_voice_ids = set()
    comment_counts = {}
    if valid_oids:
        try:
            for like in VoiceNoteLike.objects.filter(voice_id__in=valid_oids):
                vid = str(getattr(like, 'voice_id', getattr(getattr(like, 'voice', None), 'id', '')))
                if not vid:
                    continue
                like_counts[vid] = like_counts.get(vid, 0) + 1
                like_uid = getattr(like, 'user_id', None)
                if like_uid == user.pk or getattr(getattr(like, 'user', None), 'user_id', None) == user_id:
                    liked_voice_ids.add(vid)
        except Exception:
            pass
        try:
            for vc in VoiceNoteComment.objects.filter(voice_id__in=valid_oids):
                vid = str(getattr(vc, 'voice_id', getattr(getattr(vc, 'voice', None), 'id', '')))
                if vid:
                    comment_counts[vid] = comment_counts.get(vid, 0) + 1
        except Exception:
            pass

    for voice in voices:
        vid = str(getattr(voice, 'id', ''))
        voice.like_count = like_counts.get(vid, 0)
        voice.is_liked = vid in liked_voice_ids
        voice.comment_count = comment_counts.get(vid, 0)
        voice.can_like = _can_access_owner_setting(user, voice.user, 'who_can_like', cache=access_cache)
        voice.can_comment = _can_access_owner_setting(user, voice.user, 'who_can_comment', cache=access_cache)
        voice.can_share = _can_access_owner_setting(user, voice.user, 'who_can_share', cache=access_cache)

    try:
        my_friends = _get_moon_mates_for_user(user, limit=60, include_public_fallback=False)
    except Exception:
        my_friends = []
    my_groups = _get_user_groups_for_share(user)

    response = render(request, 'core/TM listen_voice.html', {
        'user': user,
        'voices': voices,
        'my_friends': my_friends,
        'my_groups': my_groups,
    })
    response['Cache-Control'] = 'private, no-store'
    return response


def toggle_voice_like_api(request):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'POST required.'}, status=405)
    u_id = request.session.get('user_id')
    if not u_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
    user = UserProfile.objects.filter(user_id=u_id).first()
    if not user:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)
    try:
        data = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'status': 'error', 'message': 'Invalid JSON payload.'}, status=400)

    voice = _get_voice_note_by_id(data.get('voice_id'))
    if not voice:
        return JsonResponse({'status': 'error', 'message': 'Voice recording not found.'}, status=404)

    access_cache = {}
    if not _can_access_owner_setting(user, voice.user, 'who_can_read', cache=access_cache):
        return JsonResponse({'status': 'error', 'message': 'You cannot access this voice recording.'}, status=403)
    if not _can_access_owner_setting(user, voice.user, 'who_can_like', cache=access_cache):
        return JsonResponse({'status': 'error', 'message': 'Likes are restricted on this voice note.'}, status=403)

    existing = VoiceNoteLike.objects.filter(voice=voice, user=user).first()
    if existing:
        existing.delete()
        liked = False
    else:
        VoiceNoteLike.objects.create(voice=voice, user=user)
        liked = True
        if voice.user.user_id != user.user_id:
            try:
                _create_notification(
                    user_id=voice.user.user_id,
                    display_id=user.user_id,
                    related_id=str(voice.id),
                    notification_type='POST_LIKE',
                    message='liked your voice recording.',
                )
            except Exception:
                pass

    likes_count = VoiceNoteLike.objects.filter(voice=voice).count()
    return JsonResponse({
        'status': 'success',
        'liked': liked,
        'likes_count': likes_count,
    })


def voice_comments_api(request, voice_id):
    u_id = request.session.get('user_id')
    if not u_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
    user = UserProfile.objects.filter(user_id=u_id).first()
    if not user:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)

    voice = _get_voice_note_by_id(voice_id)
    if not voice:
        return JsonResponse({'status': 'error', 'message': 'Voice recording not found.'}, status=404)

    access_cache = {}
    if not _can_access_owner_setting(user, voice.user, 'who_can_read', cache=access_cache):
        return JsonResponse({'status': 'error', 'message': 'You cannot view this voice recording.'}, status=403)

    if request.method == 'GET':
        comments = [
            _serialize_voice_comment(item)
            for item in VoiceNoteComment.objects.filter(voice=voice).select_related('user').order_by('created_at')
        ]
        return JsonResponse({
            'status': 'success',
            'comments': comments,
            'comment_count': len(comments),
        })

    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Method not allowed.'}, status=405)

    if not _can_access_owner_setting(user, voice.user, 'who_can_comment', cache=access_cache):
        return JsonResponse({'status': 'error', 'message': 'Comments are restricted on this voice note.'}, status=403)

    audio_file = request.FILES.get('audio') or request.FILES.get('voice_note')
    if not audio_file:
        return JsonResponse({'status': 'error', 'message': 'Only recorded voice comments are allowed.'}, status=400)

    ext = os.path.splitext(audio_file.name or '')[1].lower()
    ctype = (getattr(audio_file, 'content_type', '') or '').lower().split(';', 1)[0].strip()
    allowed_exts = {'.m4a', '.webm', '.weba', '.ogg', '.opus', '.mp3', '.wav', '.aac', '.mp4', '.3gp'}
    allowed_ctypes = {'video/webm', 'application/ogg', 'application/octet-stream', ''}
    if not ctype.startswith('audio/') and ctype not in allowed_ctypes and ext not in allowed_exts:
        return JsonResponse({'status': 'error', 'message': 'Unsupported audio format.'}, status=400)

    raw_duration = request.POST.get('duration', 0)
    try:
        duration_seconds = max(0.0, float(raw_duration or 0))
    except (TypeError, ValueError):
        duration_seconds = 0.0

    created_comment = VoiceNoteComment.objects.create(
        voice=voice,
        user=user,
        audio_file=audio_file,
        text='',
        duration_seconds=duration_seconds,
    )
    if voice.user.user_id != user.user_id:
        try:
            _create_notification(
                user_id=voice.user.user_id,
                display_id=user.user_id,
                related_id=str(voice.id),
                notification_type='COMMENT',
                message='added a voice comment on your recording.',
            )
        except Exception:
            pass

    comment_count = VoiceNoteComment.objects.filter(voice=voice).count()
    return JsonResponse({
        'status': 'success',
        'comment': _serialize_voice_comment(created_comment),
        'comment_count': comment_count,
    })


def share_voice_note_api(request):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'POST required.'}, status=405)
    u_id = request.session.get('user_id')
    if not u_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
    sender = UserProfile.objects.filter(user_id=u_id).first()
    if not sender:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)

    try:
        data = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'status': 'error', 'message': 'Invalid JSON payload.'}, status=400)

    voice_id = str(data.get('voice_id') or '').strip()
    receiver_id = str(data.get('receiver_id') or '').strip()
    group_id = str(data.get('group_id') or '').strip()
    note = str(data.get('note') or '').strip()[:500]
    if not voice_id or (not receiver_id and not group_id):
        return JsonResponse({'status': 'error', 'message': 'Voice note and target chat or group are required.'}, status=400)

    voice = _get_voice_note_by_id(voice_id)
    if not voice:
        return JsonResponse({'status': 'error', 'message': 'Voice recording not found.'}, status=404)

    access_cache = {}
    if not _can_access_owner_setting(sender, voice.user, 'who_can_read', cache=access_cache):
        return JsonResponse({'status': 'error', 'message': 'You cannot share this private voice note.'}, status=403)
    if not _can_access_owner_setting(sender, voice.user, 'who_can_share', cache=access_cache):
        return JsonResponse({'status': 'error', 'message': 'Sharing is disabled for this voice note.'}, status=403)

    if group_id:
        try:
            group_oid = ObjectId(group_id)
        except (InvalidId, TypeError, ValueError):
            return JsonResponse({'status': 'error', 'message': 'Group not found.'}, status=404)
        group = Group.objects.filter(pk=group_oid).first()
        if not group:
            return JsonResponse({'status': 'error', 'message': 'Group not found.'}, status=404)
        if not group.members.filter(user_id=u_id).exists():
            return JsonResponse({'status': 'error', 'message': 'You are not a member of this group.'}, status=403)

        GroupMessage.objects.create(
            group=group,
            sender=sender,
            body=f'moon-voice:{voice.id}',
        )
        if note:
            GroupMessage.objects.create(
                group=group,
                sender=sender,
                body=note,
            )
        return JsonResponse({
            'status': 'success',
            'group_id': str(group.id),
            'group_name': group.name,
            'chat_url': f'/group_chat/{group.id}/',
            'message': f'Shared in {group.name}',
        })

    receiver = UserProfile.objects.filter(user_id=receiver_id).first()
    if not receiver:
        return JsonResponse({'status': 'error', 'message': 'Recipient not found.'}, status=404)
    if not _can_message_user(sender, receiver, cache=access_cache):
        return JsonResponse({'status': 'error', 'message': 'Messaging is unavailable for this user.'}, status=403)
    if not _can_access_owner_setting(receiver, voice.user, 'who_can_read', cache=access_cache):
        return JsonResponse({'status': 'error', 'message': f'@{receiver.user_id} cannot view this private voice note.'}, status=403)

    Message.objects.create(
        sender=sender,
        receiver=receiver,
        body=f'moon-voice:{voice.id}',
    )
    if note:
        Message.objects.create(
            sender=sender,
            receiver=receiver,
            body=note,
        )
    if voice.user.user_id != sender.user_id:
        try:
            _create_notification(
                user_id=voice.user.user_id,
                display_id=sender.user_id,
                related_id=str(voice.id),
                notification_type='POST_SHARE',
                message=f'shared your voice recording with @{receiver.user_id}.',
            )
        except Exception:
            pass
    return JsonResponse({
        'status': 'success',
        'receiver_id': receiver.user_id,
        'chat_url': f'/personal_chat/{receiver.user_id}/',
        'message': f'Shared with @{receiver.user_id}',
    })
def _avatar_url_for_profile(profile):
    if getattr(profile, 'profile_picture', None):
        try:
            return profile.profile_picture.url
        except Exception:
            pass
    return '/static/TMimage1/dd.png'


def _get_radio_room_or_404(room_id):
    try:
        object_id = ObjectId(str(room_id))
    except (InvalidId, TypeError, ValueError) as error:
        raise Http404('Live radio room not found.') from error
    return get_object_or_404(LiveRadioRoom.objects.select_related('host'), pk=object_id)


def _user_is_radio_blocked(room, user):
    if not user:
        return True
    if user.user_id == room.host.user_id:
        return False
    if user.user_id in (room.blocked_user_ids or []):
        return True
    return (
        room.host.blocked_users.filter(pk=user.pk).exists()
        or user.blocked_users.filter(pk=room.host.pk).exists()
        or BlockList.objects.filter(blocker=room.host, blocked=user).exists()
        or BlockList.objects.filter(blocker=user, blocked=room.host).exists()
    )


def _get_room_mic_policy(room):
    policy = getattr(room, 'mic_policy', LiveRadioRoom.MIC_EVERYONE) or LiveRadioRoom.MIC_EVERYONE
    if policy not in {LiveRadioRoom.MIC_EVERYONE, LiveRadioRoom.MIC_NONE, LiveRadioRoom.MIC_MANUAL}:
        return LiveRadioRoom.MIC_EVERYONE
    return policy


def _can_user_speak_in_room(room, user):
    if not user:
        return False
    if user.user_id == room.host.user_id:
        return True
    if _user_is_radio_blocked(room, user):
        return False
    policy = _get_room_mic_policy(room)
    if policy == LiveRadioRoom.MIC_EVERYONE:
        return True
    if policy == LiveRadioRoom.MIC_NONE:
        return False
    allowed = getattr(room, 'allowed_speaker_ids', None) or []
    return user.user_id in allowed


def _can_user_chat_in_room(room, user):
    if not user:
        return False
    if user.user_id == room.host.user_id:
        return True
    if _user_is_radio_blocked(room, user):
        return False
    muted = getattr(room, 'muted_chat_user_ids', None) or []
    return user.user_id not in muted


def _serialize_radio_room(room, viewer):
    participants = list(
        LiveRadioParticipant.objects.filter(room=room, state=LiveRadioParticipant.STATE_JOINED)
        .select_related('user')
    )
    clip_count = LiveRadioSegment.objects.filter(
        room=room,
        segment_type=LiveRadioSegment.TYPE_AUDIO,
    ).count()
    voice_count = sum(1 for p in participants if _can_user_speak_in_room(room, p.user))
    chat_count = sum(1 for p in participants if _can_user_chat_in_room(room, p.user))
    return {
        'id': str(room.id),
        'title': room.title,
        'description': room.description or '',
        'status': room.status,
        'mic_policy': _get_room_mic_policy(room),
        'allowed_speaker_ids': list(getattr(room, 'allowed_speaker_ids', None) or []),
        'muted_chat_user_ids': list(getattr(room, 'muted_chat_user_ids', None) or []),
        'host_id': room.host.user_id,
        'host_name': f'{room.host.first_name} {room.host.last_name}'.strip() or room.host.user_id,
        'host_avatar': _avatar_url_for_profile(room.host),
        'is_host': bool(viewer and viewer.user_id == room.host.user_id),
        'can_speak': _can_user_speak_in_room(room, viewer),
        'can_chat': _can_user_chat_in_room(room, viewer),
        'active_count': len(participants),
        'voice_session_count': voice_count,
        'chat_session_count': chat_count,
        'clip_count': clip_count,
        'created_at': room.created_at.isoformat() if room.created_at else '',
        'ended_at': room.ended_at.isoformat() if room.ended_at else '',
        'posted_at': room.posted_at.isoformat() if room.posted_at else '',
    }


def _iso_utc_timestamp(dt):
    if not dt:
        return ''
    if timezone.is_naive(dt):
        dt = dt.replace(tzinfo=dt_timezone.utc)
    return dt.astimezone(dt_timezone.utc).isoformat()


def _serialize_radio_segment(segment):
    audio_url = ''
    if segment.audio_file:
        try:
            audio_url = segment.audio_file.url
        except Exception:
            audio_url = ''
    return {
        'id': str(segment.id),
        'seq': segment.seq,
        'segment_type': segment.segment_type,
        'speaker_id': segment.speaker.user_id,
        'speaker_name': f'{segment.speaker.first_name} {segment.speaker.last_name}'.strip() or segment.speaker.user_id,
        'speaker_avatar': _avatar_url_for_profile(segment.speaker),
        'audio_url': audio_url,
        'message_text': segment.message_text or '',
        'duration_seconds': segment.duration_seconds or 0,
        'created_at': segment.created_at.strftime('%I:%M %p') if segment.created_at else '',
        'created_at_iso': _iso_utc_timestamp(segment.created_at),
    }


def _can_join_public_radio_or_voice(viewer, owner, room=None):
    if not viewer or not owner:
        return False
    if viewer.user_id == owner.user_id:
        return True
    if room is not None:
        if _user_is_radio_blocked(room, viewer):
            return False
    elif (
        owner.blocked_users.filter(pk=viewer.pk).exists()
        or viewer.blocked_users.filter(pk=owner.pk).exists()
        or BlockList.objects.filter(blocker=owner, blocked=viewer).exists()
        or BlockList.objects.filter(blocker=viewer, blocked=owner).exists()
    ):
        return False
    if not getattr(owner, 'is_private', False):
        return getattr(owner, 'who_can_radio', 'all_over') != 'no_one'
    return _can_access_owner_setting(viewer, owner, 'who_can_radio')


def _build_join_radio_session_payload(viewer):
    now = timezone.now()
    cutoff = now - timedelta(seconds=45)
    voice_recordings = []
    seen_rec_users = set()
    active_recs = ActiveVoiceRecording.objects.filter(
        status=ActiveVoiceRecording.STATUS_RECORDING,
        last_ping_at__gte=cutoff,
    ).select_related('user', 'room').order_by('-started_at')

    for rec in active_recs:
        owner = rec.user
        if not owner or owner.user_id in seen_rec_users:
            continue
        if getattr(owner, 'is_private', False):
            continue
        if not _can_join_public_radio_or_voice(viewer, owner, rec.room):
            continue
        seen_rec_users.add(owner.user_id)
        room_id = ''
        joiner_count = 0
        if rec.room and rec.room.status == LiveRadioRoom.STATUS_LIVE:
            room_id = str(rec.room.id)
            joiner_count = LiveRadioParticipant.objects.filter(
                room=rec.room,
                state=LiveRadioParticipant.STATE_JOINED,
            ).count()
        started = rec.started_at or now
        elapsed = max(1, int((now - started).total_seconds()))
        voice_recordings.append({
            'id': str(rec.id),
            'user_id': owner.user_id,
            'full_name': f'{owner.first_name} {owner.last_name}'.strip() or owner.user_id,
            'avatar': _avatar_url_for_profile(owner),
            'title': rec.title or f"@{owner.user_id}'s Voice Recording",
            'elapsed_seconds': elapsed,
            'room_id': room_id,
            'joiner_count': joiner_count,
            'is_mine': bool(viewer and viewer.user_id == owner.user_id),
        })

    live_rooms = []
    for room in LiveRadioRoom.objects.filter(status=LiveRadioRoom.STATUS_LIVE).select_related('host').order_by('-created_at'):
        if getattr(room.host, 'is_private', False):
            continue
        if not _can_join_public_radio_or_voice(viewer, room.host, room):
            continue
        live_rooms.append(_serialize_radio_room(room, viewer))

    return {
        'voice_recordings': voice_recordings,
        'live_rooms': live_rooms,
    }


def _build_live_lobby_payload(viewer):
    live_rooms = []
    for room in LiveRadioRoom.objects.filter(status=LiveRadioRoom.STATUS_LIVE).select_related('host').order_by('-created_at'):
        if _user_is_radio_blocked(room, viewer):
            continue
        if not _can_join_public_radio_or_voice(viewer, room.host, room):
            continue
        live_rooms.append(_serialize_radio_room(room, viewer))

    pending_ended = LiveRadioRoom.objects.filter(
        host=viewer,
        status=LiveRadioRoom.STATUS_ENDED,
    ).select_related('host').order_by('-ended_at', '-created_at').first()
    return {
        'live_rooms': live_rooms,
        'pending_ended_room': _serialize_radio_room(pending_ended, viewer) if pending_ended else None,
    }


def _sort_dt_timestamp(dt):
    if not dt:
        return 0.0
    try:
        return float(dt.timestamp())
    except Exception:
        return 0.0


def _serialize_radio_show_card(room, me, access_cache, like_counts, liked_room_ids, comment_counts):
    segments = list(
        LiveRadioSegment.objects.filter(room=room).select_related('speaker').order_by('seq')
    )
    audio_clips = [
        _serialize_radio_segment(seg)
        for seg in segments
        if seg.segment_type == LiveRadioSegment.TYPE_AUDIO and seg.audio_file
    ]
    chat_notes = [
        _serialize_radio_segment(seg)
        for seg in segments
        if seg.segment_type == LiveRadioSegment.TYPE_TEXT and seg.message_text
    ]
    speaker_ids = []
    seen_speakers = set()
    for seg in segments:
        if seg.segment_type == LiveRadioSegment.TYPE_AUDIO and seg.speaker.user_id not in seen_speakers:
            seen_speakers.add(seg.speaker.user_id)
            speaker_ids.append(seg.speaker.user_id)
    participant_count = LiveRadioParticipant.objects.filter(room=room).count()
    rid = str(room.id)
    return {
        'id': rid,
        'title': room.title,
        'description': room.description or '',
        'status': room.status,
        'host': room.host,
        'host_avatar': _avatar_url_for_profile(room.host),
        'is_host': room.host.user_id == me.user_id,
        'is_live': room.status == LiveRadioRoom.STATUS_LIVE,
        'created_at': room.created_at,
        'ended_at': room.ended_at,
        'posted_at': room.posted_at or room.created_at,
        'participant_count': max(participant_count, len(speaker_ids), 1),
        'clip_count': len(audio_clips),
        'speakers': speaker_ids,
        'audio_clips_json': json.dumps(audio_clips),
        'chat_notes': chat_notes[-10:],
        'like_count': like_counts.get(rid, 0),
        'is_liked': rid in liked_room_ids,
        'comment_count': comment_counts.get(rid, 0),
        'can_like': _can_access_owner_setting(me, room.host, 'who_can_like', cache=access_cache),
        'can_comment': _can_access_owner_setting(me, room.host, 'who_can_comment', cache=access_cache),
        'can_share': _can_access_owner_setting(me, room.host, 'who_can_share', cache=access_cache),
        'live_join_url': f'/radio/?room={rid}',
    }


def _serialize_radio_shows_batch(rooms, me, access_cache=None):
    if not rooms:
        return []
    cache = access_cache if access_cache is not None else {}
    valid_room_oids = []
    for room in rooms:
        try:
            valid_room_oids.append(ObjectId(str(room.id)))
        except (InvalidId, TypeError, ValueError):
            pass

    like_counts = {}
    liked_room_ids = set()
    comment_counts = {}
    me_uid = getattr(me, 'user_id', None)
    me_pk = getattr(me, 'pk', None)
    if valid_room_oids:
        try:
            for like in LiveRadioShowLike.objects.filter(room_id__in=valid_room_oids):
                rid = str(getattr(like, 'room_id', getattr(getattr(like, 'room', None), 'id', '')))
                if not rid:
                    continue
                like_counts[rid] = like_counts.get(rid, 0) + 1
                like_uid = getattr(like, 'user_id', None)
                if like_uid == me_pk or getattr(getattr(like, 'user', None), 'user_id', None) == me_uid:
                    liked_room_ids.add(rid)
        except Exception:
            pass
        try:
            for vc in LiveRadioVoiceComment.objects.filter(room_id__in=valid_room_oids):
                rid = str(getattr(vc, 'room_id', getattr(getattr(vc, 'room', None), 'id', '')))
                if rid:
                    comment_counts[rid] = comment_counts.get(rid, 0) + 1
        except Exception:
            pass

    return [
        _serialize_radio_show_card(room, me, cache, like_counts, liked_room_ids, comment_counts)
        for room in rooms
    ]


def _load_profile_live_radios(me, target_user, is_own_profile, can_view_content, access_cache=None):
    if not can_view_content:
        return []
    cache = access_cache if access_cache is not None else {}
    if not is_own_profile and not _can_access_owner_setting(me, target_user, 'who_can_radio', cache=cache):
        return []
    try:
        rooms = list(
            LiveRadioRoom.objects.filter(host=target_user)
            .select_related('host')
            .order_by('-created_at')[:60]
        )
    except Exception:
        return []

    visible_statuses = {LiveRadioRoom.STATUS_LIVE, LiveRadioRoom.STATUS_POSTED}
    filtered = [r for r in rooms if getattr(r, 'status', '') in visible_statuses]
    filtered.sort(
        key=lambda r: (
            1 if getattr(r, 'status', '') == LiveRadioRoom.STATUS_LIVE else 0,
            _sort_dt_timestamp(getattr(r, 'posted_at', None) or getattr(r, 'created_at', None)),
        ),
        reverse=True,
    )
    return _serialize_radio_shows_batch(filtered, me, cache)


def start_radio_view(request):
    user_id = request.session.get('user_id')
    if not user_id:
        return redirect('tm_enters')
    me = UserProfile.objects.filter(user_id=user_id).first()
    if not me:
        return redirect('tm_enters')

    live_rooms_raw = list(
        LiveRadioRoom.objects.filter(status=LiveRadioRoom.STATUS_LIVE)
        .select_related('host')
        .order_by('-created_at')[:15]
    )
    posted_rooms_raw = list(
        LiveRadioRoom.objects.filter(status=LiveRadioRoom.STATUS_POSTED)
        .select_related('host')
        .order_by('-posted_at', '-created_at')[:30]
    )

    access_cache = {}
    visible_live_rooms = [
        room for room in live_rooms_raw
        if _can_access_owner_setting(me, room.host, 'who_can_radio', cache=access_cache)
        and not _user_is_radio_blocked(room, me)
    ]
    visible_posted_rooms = [
        room for room in posted_rooms_raw
        if _can_access_owner_setting(me, room.host, 'who_can_radio', cache=access_cache)
    ]

    live_shows = _serialize_radio_shows_batch(visible_live_rooms, me, access_cache)
    posted_shows = _serialize_radio_shows_batch(visible_posted_rooms, me, access_cache)

    try:
        my_friends = _get_moon_mates_for_user(me, limit=60, include_public_fallback=False)
    except Exception:
        my_friends = []
    my_groups = _get_user_groups_for_share(me)

    highlighted_show_id = (request.GET.get('show') or '').strip()
    autoplay_show = (request.GET.get('autoplay') or '').strip().lower() in ('1', 'true', 'yes')

    response = render(request, 'core/TM start_radio.html', {
        'user': me,
        'live_shows': live_shows,
        'posted_shows': posted_shows,
        'my_friends': my_friends,
        'my_groups': my_groups,
        'highlighted_show_id': highlighted_show_id,
        'autoplay_show': autoplay_show,
    })
    response['Cache-Control'] = 'private, no-store'
    return response


def radio_view(request):
    user_id = request.session.get('user_id')
    if not user_id:
        return redirect('tm_enters')
    me = UserProfile.objects.filter(user_id=user_id).first()
    if not me:
        return redirect('tm_enters')

    lobby = _build_live_lobby_payload(me)
    requested_room_id = (request.GET.get('room') or '').strip()
    initial_room = None
    blocked_notice = ''
    if requested_room_id:
        try:
            candidate = _get_radio_room_or_404(requested_room_id)
            if _user_is_radio_blocked(candidate, me):
                blocked_notice = f'You were removed and blocked from this live radio by @{candidate.host.user_id}.'
            elif candidate.status == LiveRadioRoom.STATUS_LIVE and _can_join_public_radio_or_voice(me, candidate.host, candidate):
                initial_room = _serialize_radio_room(candidate, me)
            elif candidate.status == LiveRadioRoom.STATUS_ENDED and candidate.host.user_id == me.user_id:
                initial_room = _serialize_radio_room(candidate, me)
        except Http404:
            pass

    if initial_room is None and lobby['pending_ended_room']:
        initial_room = lobby['pending_ended_room']

    response = render(request, 'core/TM radio.html', {
        'user': me,
        'me_avatar': _avatar_url_for_profile(me),
        'live_rooms': lobby['live_rooms'],
        'initial_room_json': json.dumps(initial_room) if initial_room else 'null',
        'blocked_notice': blocked_notice,
    })
    response['Cache-Control'] = 'private, no-store'
    return response


def live_radio_lobby_api(request):
    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
    me = UserProfile.objects.filter(user_id=user_id).first()
    if not me:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)
    return JsonResponse({'status': 'success', **_build_live_lobby_payload(me)})


@require_POST
def start_live_radio_api(request):
    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
    me = UserProfile.objects.filter(user_id=user_id).first()
    if not me:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)

    title = ''
    description = ''
    mic_policy = LiveRadioRoom.MIC_EVERYONE
    if request.content_type and 'application/json' in request.content_type:
        try:
            payload = json.loads(request.body.decode('utf-8'))
            title = str(payload.get('title') or '').strip()
            description = str(payload.get('description') or '').strip()
            mic_policy = str(payload.get('mic_policy') or LiveRadioRoom.MIC_EVERYONE).strip()
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({'status': 'error', 'message': 'Invalid request payload.'}, status=400)
    else:
        title = (request.POST.get('title') or '').strip()
        description = (request.POST.get('description') or '').strip()
        mic_policy = (request.POST.get('mic_policy') or LiveRadioRoom.MIC_EVERYONE).strip()

    if mic_policy not in {LiveRadioRoom.MIC_EVERYONE, LiveRadioRoom.MIC_NONE, LiveRadioRoom.MIC_MANUAL}:
        mic_policy = LiveRadioRoom.MIC_EVERYONE

    if not title:
        title = f"@{me.user_id}'s Live Radio"

    room = LiveRadioRoom.objects.create(
        host=me,
        title=title[:120],
        description=description[:500],
        status=LiveRadioRoom.STATUS_LIVE,
        mic_policy=mic_policy,
        allowed_speaker_ids=[],
        muted_chat_user_ids=[],
        blocked_user_ids=[],
    )
    LiveRadioParticipant.objects.create(
        room=room,
        user=me,
        state=LiveRadioParticipant.STATE_JOINED,
    )
    LiveRadioSegment.objects.create(
        room=room,
        speaker=me,
        seq=1,
        segment_type=LiveRadioSegment.TYPE_SYSTEM,
        message_text=f'@{me.user_id} started the live voice radio.',
    )
    return JsonResponse({'status': 'success', 'room': _serialize_radio_room(room, me)})


@require_POST
def join_live_radio_api(request, room_id):
    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
    me = UserProfile.objects.filter(user_id=user_id).first()
    if not me:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)

    room = _get_radio_room_or_404(room_id)
    if room.status != LiveRadioRoom.STATUS_LIVE:
        return JsonResponse({'status': 'error', 'message': 'This live radio has already ended.'}, status=400)
    if _user_is_radio_blocked(room, me):
        return JsonResponse({
            'status': 'blocked',
            'blocked': True,
            'message': f'You were blocked from this live radio by @{room.host.user_id}.',
        }, status=403)
    if not _can_join_public_radio_or_voice(me, room.host, room):
        return JsonResponse({'status': 'error', 'message': 'You cannot join this radio room.'}, status=403)

    participant = LiveRadioParticipant.objects.filter(room=room, user=me).first()
    was_joined = participant is not None and participant.state == LiveRadioParticipant.STATE_JOINED
    if participant is None:
        participant = LiveRadioParticipant.objects.create(
            room=room,
            user=me,
            state=LiveRadioParticipant.STATE_JOINED,
            last_seen_at=timezone.now(),
        )
    else:
        participant.state = LiveRadioParticipant.STATE_JOINED
        participant.last_seen_at = timezone.now()
        participant.save(update_fields=['state', 'last_seen_at'])

    if not was_joined and me.user_id != room.host.user_id:
        last_seg = LiveRadioSegment.objects.filter(room=room).order_by('-seq').first()
        next_seq = (last_seg.seq + 1) if last_seg else 1
        LiveRadioSegment.objects.create(
            room=room,
            speaker=me,
            seq=next_seq,
            segment_type=LiveRadioSegment.TYPE_SYSTEM,
            message_text=f'@{me.user_id} joined the live radio.',
        )

    return JsonResponse({
        'status': 'success',
        'blocked': False,
        'room': _serialize_radio_room(room, me),
    })


@require_POST
def leave_live_radio_api(request, room_id):
    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
    me = UserProfile.objects.filter(user_id=user_id).first()
    if not me:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)

    room = _get_radio_room_or_404(room_id)
    participant = LiveRadioParticipant.objects.filter(room=room, user=me).first()
    if participant and participant.state == LiveRadioParticipant.STATE_JOINED:
        participant.state = LiveRadioParticipant.STATE_LEFT
        participant.last_seen_at = timezone.now()
        participant.save(update_fields=['state', 'last_seen_at'])
    return JsonResponse({'status': 'success'})


def live_radio_state_api(request, room_id):
    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
    me = UserProfile.objects.filter(user_id=user_id).first()
    if not me:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)

    room = _get_radio_room_or_404(room_id)
    if _user_is_radio_blocked(room, me):
        return JsonResponse({
            'status': 'blocked',
            'blocked': True,
            'message': f'You were removed and blocked from this live radio by @{room.host.user_id}.',
        }, status=403)
    if not _can_join_public_radio_or_voice(me, room.host, room):
        return JsonResponse({'status': 'error', 'message': 'You cannot access this radio room.'}, status=403)

    if room.status == LiveRadioRoom.STATUS_LIVE:
        participant = LiveRadioParticipant.objects.filter(room=room, user=me).first()
        if participant and participant.state == LiveRadioParticipant.STATE_JOINED:
            participant.last_seen_at = timezone.now()
            participant.save(update_fields=['last_seen_at'])

    try:
        after_seq = int(request.GET.get('after_seq', 0) or 0)
    except ValueError:
        after_seq = 0

    segments = list(
        LiveRadioSegment.objects.filter(room=room, seq__gt=after_seq)
        .select_related('speaker')
        .order_by('seq')
    )
    participants = [
        {
            'user_id': p.user.user_id,
            'full_name': f'{p.user.first_name} {p.user.last_name}'.strip() or p.user.user_id,
            'avatar': _avatar_url_for_profile(p.user),
            'is_host': p.user.user_id == room.host.user_id,
            'can_speak': _can_user_speak_in_room(room, p.user),
            'is_manual_mic': p.user.user_id in (getattr(room, 'allowed_speaker_ids', None) or []),
            'can_chat': _can_user_chat_in_room(room, p.user),
        }
        for p in LiveRadioParticipant.objects.filter(
            room=room,
            state=LiveRadioParticipant.STATE_JOINED,
        ).select_related('user')
    ]
    blocked_list = list(room.blocked_user_ids or []) if me.user_id == room.host.user_id else []
    return JsonResponse({
        'status': 'success',
        'blocked': False,
        'room': _serialize_radio_room(room, me),
        'participants': participants,
        'blocked_users': blocked_list,
        'segments': [_serialize_radio_segment(seg) for seg in segments],
    })


@require_POST
def speak_live_radio_api(request, room_id):
    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
    me = UserProfile.objects.filter(user_id=user_id).first()
    if not me:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)

    room = _get_radio_room_or_404(room_id)
    if room.status != LiveRadioRoom.STATUS_LIVE:
        return JsonResponse({'status': 'error', 'message': 'This live radio has ended.'}, status=400)
    if _user_is_radio_blocked(room, me):
        return JsonResponse({
            'status': 'blocked',
            'blocked': True,
            'message': f'You are blocked from speaking in this live radio by @{room.host.user_id}.',
        }, status=403)
    if not _can_join_public_radio_or_voice(me, room.host, room):
        return JsonResponse({'status': 'error', 'message': 'You cannot participate in this radio room.'}, status=403)

    participant = LiveRadioParticipant.objects.filter(room=room, user=me).first()
    if participant is None:
        LiveRadioParticipant.objects.create(room=room, user=me, state=LiveRadioParticipant.STATE_JOINED)
    elif participant.state != LiveRadioParticipant.STATE_JOINED:
        participant.state = LiveRadioParticipant.STATE_JOINED
        participant.last_seen_at = timezone.now()
        participant.save(update_fields=['state', 'last_seen_at'])

    audio_file = request.FILES.get('audio')
    if audio_file:
        if not _can_user_speak_in_room(room, me):
            return JsonResponse({
                'status': 'error',
                'mic_allowed': False,
                'message': f'Host @{room.host.user_id} has turned off your mic permission.',
            }, status=403)
        ext = os.path.splitext(audio_file.name or '')[1].lower()
        ctype = (getattr(audio_file, 'content_type', '') or '').lower()
        if not ctype.startswith('audio/') and ext not in {'.m4a', '.webm', '.ogg', '.mp3', '.wav', '.aac'}:
            return JsonResponse({'status': 'error', 'message': 'Unsupported audio format.'}, status=400)
        try:
            duration = float(request.POST.get('duration', 0) or 0)
        except ValueError:
            duration = 0.0
        last_seg = LiveRadioSegment.objects.filter(room=room).order_by('-seq').first()
        next_seq = (last_seg.seq + 1) if last_seg else 1
        segment = LiveRadioSegment.objects.create(
            room=room,
            speaker=me,
            seq=next_seq,
            segment_type=LiveRadioSegment.TYPE_AUDIO,
            audio_file=audio_file,
            duration_seconds=max(0.0, duration),
        )
        return JsonResponse({'status': 'success', 'segment': _serialize_radio_segment(segment)})

    message_text = ''
    if request.content_type and 'application/json' in request.content_type:
        try:
            payload = json.loads(request.body.decode('utf-8'))
            message_text = str(payload.get('message_text') or '').strip()
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({'status': 'error', 'message': 'Invalid chat message.'}, status=400)
    else:
        message_text = (request.POST.get('message_text') or '').strip()

    if not message_text:
        return JsonResponse({'status': 'error', 'message': 'Speak or type a message first.'}, status=400)

    if not _can_user_chat_in_room(room, me):
        return JsonResponse({
            'status': 'error',
            'chat_allowed': False,
            'message': f'Host @{room.host.user_id} has disabled chat for your account.',
        }, status=403)

    last_seg = LiveRadioSegment.objects.filter(room=room).order_by('-seq').first()
    next_seq = (last_seg.seq + 1) if last_seg else 1
    segment = LiveRadioSegment.objects.create(
        room=room,
        speaker=me,
        seq=next_seq,
        segment_type=LiveRadioSegment.TYPE_TEXT,
        message_text=message_text[:500],
    )
    return JsonResponse({'status': 'success', 'segment': _serialize_radio_segment(segment)})


@require_POST
def block_live_radio_user_api(request, room_id):
    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
    me = UserProfile.objects.filter(user_id=user_id).first()
    if not me:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)

    room = _get_radio_room_or_404(room_id)
    if room.host.user_id != me.user_id:
        return JsonResponse({'status': 'error', 'message': 'Only the radio host can remove or block users.'}, status=403)

    if request.content_type and 'application/json' in request.content_type:
        try:
            payload = json.loads(request.body.decode('utf-8'))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({'status': 'error', 'message': 'Invalid request.'}, status=400)
        target_user_id = str(payload.get('target_user_id') or '').strip()
        action = str(payload.get('action') or 'block').strip().lower()
    else:
        target_user_id = (request.POST.get('target_user_id') or '').strip()
        action = (request.POST.get('action') or 'block').strip().lower()

    if not target_user_id or target_user_id == me.user_id:
        return JsonResponse({'status': 'error', 'message': 'Invalid target user.'}, status=400)

    target_user = UserProfile.objects.filter(user_id=target_user_id).first()
    blocked = list(room.blocked_user_ids or [])
    new_state = None
    if action == 'unblock':
        blocked = [u for u in blocked if u != target_user_id]
        room.blocked_user_ids = blocked
        room.save(update_fields=['blocked_user_ids'])
        new_state = LiveRadioParticipant.STATE_LEFT
    else:
        if target_user_id not in blocked:
            blocked.append(target_user_id)
            room.blocked_user_ids = blocked
            room.save(update_fields=['blocked_user_ids'])
        new_state = LiveRadioParticipant.STATE_BLOCKED
        last_seg = LiveRadioSegment.objects.filter(room=room).order_by('-seq').first()
        next_seq = (last_seg.seq + 1) if last_seg else 1
        LiveRadioSegment.objects.create(
            room=room,
            speaker=me,
            seq=next_seq,
            segment_type=LiveRadioSegment.TYPE_SYSTEM,
            message_text=f'@{target_user_id} was removed and blocked from the live radio.',
        )

    if target_user is not None and new_state is not None:
        for participant in LiveRadioParticipant.objects.filter(room=room, user=target_user):
            participant.state = new_state
            participant.save(update_fields=['state'])

    return JsonResponse({'status': 'success', 'blocked_user_ids': blocked})


@require_POST
def update_live_radio_permissions_api(request, room_id):
    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
    me = UserProfile.objects.filter(user_id=user_id).first()
    if not me:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)

    room = _get_radio_room_or_404(room_id)
    if room.host.user_id != me.user_id:
        return JsonResponse({'status': 'error', 'message': 'Only the host can manage mic and chat permissions.'}, status=403)
    if room.status != LiveRadioRoom.STATUS_LIVE:
        return JsonResponse({'status': 'error', 'message': 'This live radio has ended.'}, status=400)

    try:
        payload = json.loads(request.body.decode('utf-8')) if (request.content_type and 'application/json' in request.content_type) else request.POST
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'status': 'error', 'message': 'Invalid permission payload.'}, status=400)

    mic_policy = str(payload.get('mic_policy') or '').strip()
    action = str(payload.get('action') or '').strip().lower()
    target_user_id = str(payload.get('target_user_id') or '').strip()

    allowed = list(getattr(room, 'allowed_speaker_ids', None) or [])
    muted_chat = list(getattr(room, 'muted_chat_user_ids', None) or [])
    system_note = ''

    if mic_policy in {LiveRadioRoom.MIC_EVERYONE, LiveRadioRoom.MIC_NONE, LiveRadioRoom.MIC_MANUAL}:
        room.mic_policy = mic_policy
        if mic_policy == LiveRadioRoom.MIC_EVERYONE:
            system_note = f'Host @{me.user_id} allowed mic for everyone.'
        elif mic_policy == LiveRadioRoom.MIC_NONE:
            system_note = f'Host @{me.user_id} turned mic off for listeners.'
        else:
            system_note = f'Host @{me.user_id} switched to manual mic selection.'

    if target_user_id and target_user_id != room.host.user_id:
        if action in {'allow_mic', 'revoke_mic', 'toggle_mic'}:
            if room.mic_policy != LiveRadioRoom.MIC_MANUAL:
                room.mic_policy = LiveRadioRoom.MIC_MANUAL
            currently_allowed = target_user_id in allowed
            enable_mic = (action == 'allow_mic') or (action == 'toggle_mic' and not currently_allowed)
            if enable_mic and target_user_id not in allowed:
                allowed.append(target_user_id)
                system_note = f'Host allowed @{target_user_id} to speak live.'
            elif not enable_mic and target_user_id in allowed:
                allowed.remove(target_user_id)
                system_note = f'Host turned off mic for @{target_user_id}.'
        elif action in {'allow_chat', 'mute_chat', 'toggle_chat'}:
            currently_muted = target_user_id in muted_chat
            allow_chat = (action == 'allow_chat') or (action == 'toggle_chat' and currently_muted)
            if allow_chat and target_user_id in muted_chat:
                muted_chat.remove(target_user_id)
                system_note = f'Host allowed chat for @{target_user_id}.'
            elif not allow_chat and target_user_id not in muted_chat:
                muted_chat.append(target_user_id)
                system_note = f'Host muted chat for @{target_user_id}.'

    room.allowed_speaker_ids = allowed
    room.muted_chat_user_ids = muted_chat
    room.save(update_fields=['mic_policy', 'allowed_speaker_ids', 'muted_chat_user_ids'])

    if system_note:
        last_seg = LiveRadioSegment.objects.filter(room=room).order_by('-seq').first()
        next_seq = (last_seg.seq + 1) if last_seg else 1
        LiveRadioSegment.objects.create(
            room=room,
            speaker=me,
            seq=next_seq,
            segment_type=LiveRadioSegment.TYPE_SYSTEM,
            message_text=system_note,
        )

    return JsonResponse({
        'status': 'success',
        'room': _serialize_radio_room(room, me),
    })


@require_POST
def finish_live_radio_api(request, room_id):
    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
    me = UserProfile.objects.filter(user_id=user_id).first()
    if not me:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)

    room = _get_radio_room_or_404(room_id)
    if room.host.user_id != me.user_id:
        return JsonResponse({'status': 'error', 'message': 'Only the host can finish this live radio.'}, status=403)

    if room.status == LiveRadioRoom.STATUS_LIVE:
        room.status = LiveRadioRoom.STATUS_ENDED
        room.ended_at = timezone.now()
        room.save(update_fields=['status', 'ended_at'])
        last_seg = LiveRadioSegment.objects.filter(room=room).order_by('-seq').first()
        next_seq = (last_seg.seq + 1) if last_seg else 1
        LiveRadioSegment.objects.create(
            room=room,
            speaker=me,
            seq=next_seq,
            segment_type=LiveRadioSegment.TYPE_SYSTEM,
            message_text=f'@{me.user_id} finished the live radio.',
        )

    return JsonResponse({
        'status': 'success',
        'room': _serialize_radio_room(room, me),
    })


@require_POST
def archive_unposted_radio_api(request, room_id):
    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
    me = UserProfile.objects.filter(user_id=user_id).first()
    if not me:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)

    room = _get_radio_room_or_404(room_id)
    if room.host.user_id != me.user_id:
        return JsonResponse({'status': 'error', 'message': 'Only the host can save this live radio.'}, status=403)

    if room.status != LiveRadioRoom.STATUS_POSTED:
        room.status = LiveRadioRoom.STATUS_SAVED_HISTORY
        if room.ended_at is None:
            room.ended_at = timezone.now()
        room.save(update_fields=['status', 'ended_at'])

    return JsonResponse({
        'status': 'success',
        'history_url': '/live_radio_history/',
        'room': _serialize_radio_room(room, me),
    })


def live_radio_history_view(request):
    user_id = request.session.get('user_id')
    if not user_id:
        return redirect('tm_enters')
    me = UserProfile.objects.filter(user_id=user_id).first()
    if not me:
        return redirect('tm_enters')

    rooms = list(
        LiveRadioRoom.objects.filter(host=me)
        .select_related('host')
        .order_by('-created_at')[:80]
    )
    unposted_statuses = {LiveRadioRoom.STATUS_ENDED, LiveRadioRoom.STATUS_SAVED_HISTORY}
    unposted_rooms = [r for r in rooms if getattr(r, 'status', '') in unposted_statuses]
    unposted_rooms.sort(
        key=lambda r: _sort_dt_timestamp(getattr(r, 'ended_at', None) or getattr(r, 'created_at', None)),
        reverse=True,
    )
    history_shows = _serialize_radio_shows_batch(unposted_rooms, me)

    response = render(request, 'core/TM live radio history.html', {
        'user': me,
        'history_shows': history_shows,
    })
    response['Cache-Control'] = 'private, no-store'
    return response


@require_POST
def post_live_radio_api(request, room_id):
    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
    me = UserProfile.objects.filter(user_id=user_id).first()
    if not me:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)

    room = _get_radio_room_or_404(room_id)
    if room.host.user_id != me.user_id:
        return JsonResponse({'status': 'error', 'message': 'Only the host can post this live radio.'}, status=403)

    title = ''
    description = ''
    if request.content_type and 'application/json' in request.content_type:
        try:
            payload = json.loads(request.body.decode('utf-8'))
            title = str(payload.get('title') or '').strip()
            description = str(payload.get('description') or '').strip()
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({'status': 'error', 'message': 'Invalid post payload.'}, status=400)
    else:
        title = (request.POST.get('title') or '').strip()
        description = (request.POST.get('description') or '').strip()

    if title:
        room.title = title[:120]
    if description:
        room.description = description[:500]
    if room.ended_at is None:
        room.ended_at = timezone.now()
    room.status = LiveRadioRoom.STATUS_POSTED
    room.posted_at = timezone.now()
    room.save(update_fields=['title', 'description', 'status', 'ended_at', 'posted_at'])

    return JsonResponse({
        'status': 'success',
        'url': '/start_radio/',
        'room_id': str(room.id),
    })


@require_POST
def delete_posted_radio_api(request, room_id):
    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
    me = UserProfile.objects.filter(user_id=user_id).first()
    if not me:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)

    room = _get_radio_room_or_404(room_id)
    if room.host.user_id != me.user_id:
        return JsonResponse({'status': 'error', 'message': 'Only the host can delete this radio show.'}, status=403)
    for seg in LiveRadioSegment.objects.filter(room=room):
        if seg.audio_file:
            try:
                seg.audio_file.delete(save=False)
            except Exception:
                pass
    LiveRadioSegment.objects.filter(room=room).delete()
    LiveRadioParticipant.objects.filter(room=room).delete()
    try:
        LiveRadioShowLike.objects.filter(room=room).delete()
        LiveRadioVoiceComment.objects.filter(room=room).delete()
    except Exception:
        pass
    room.delete()
    return JsonResponse({'status': 'success'})


def _serialize_radio_voice_comment(comment):
    audio_url = ''
    if getattr(comment, 'audio_file', None) and getattr(comment.audio_file, 'name', None):
        try:
            audio_url = comment.audio_file.url
        except Exception:
            audio_url = ''
    created = getattr(comment, 'created_at', None)
    return {
        'id': str(getattr(comment, 'id', '')),
        'user': getattr(getattr(comment, 'user', None), 'user_id', 'moon_user'),
        'avatar': _avatar_url_for_profile(getattr(comment, 'user', None)),
        'audio_url': audio_url,
        'duration_seconds': float(getattr(comment, 'duration_seconds', 0.0) or 0.0),
        'time_ago': _format_relative_time_ago(created) if created else 'Just now',
    }


def open_radio_show_view(request, room_id):
    u_id = request.session.get('user_id')
    if not u_id:
        return redirect('tm_enters')
    try:
        room = _get_radio_room_or_404(room_id)
    except Http404:
        return redirect('/start_radio/')
    if room.status == LiveRadioRoom.STATUS_LIVE:
        return redirect(f'/radio/?room={room.id}')
    return redirect(f'/start_radio/?show={room.id}&autoplay=1#show-{room.id}')


def toggle_radio_show_like_api(request):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'POST required.'}, status=405)
    u_id = request.session.get('user_id')
    if not u_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
    user = UserProfile.objects.filter(user_id=u_id).first()
    if not user:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)
    try:
        data = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'status': 'error', 'message': 'Invalid JSON payload.'}, status=400)

    try:
        room = _get_radio_room_or_404(data.get('room_id'))
    except Http404:
        return JsonResponse({'status': 'error', 'message': 'Radio show not found.'}, status=404)

    access_cache = {}
    if not _can_access_owner_setting(user, room.host, 'who_can_radio', cache=access_cache):
        return JsonResponse({'status': 'error', 'message': 'You cannot access this radio show.'}, status=403)
    if _user_is_radio_blocked(room, user):
        return JsonResponse({'status': 'error', 'message': 'You are blocked from this radio show.'}, status=403)
    if not _can_access_owner_setting(user, room.host, 'who_can_like', cache=access_cache):
        return JsonResponse({'status': 'error', 'message': 'Likes are restricted on this radio show.'}, status=403)

    existing = LiveRadioShowLike.objects.filter(room=room, user=user).first()
    if existing:
        existing.delete()
        liked = False
    else:
        LiveRadioShowLike.objects.create(room=room, user=user)
        liked = True
        if room.host.user_id != user.user_id:
            try:
                _create_notification(
                    user_id=room.host.user_id,
                    display_id=user.user_id,
                    related_id=str(room.id),
                    notification_type='POST_LIKE',
                    message=f'liked your radio show "{room.title[:40]}".',
                )
            except Exception:
                pass

    likes_count = LiveRadioShowLike.objects.filter(room=room).count()
    return JsonResponse({
        'status': 'success',
        'liked': liked,
        'likes_count': likes_count,
    })


def radio_voice_comments_api(request, room_id):
    u_id = request.session.get('user_id')
    if not u_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
    user = UserProfile.objects.filter(user_id=u_id).first()
    if not user:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)

    try:
        room = _get_radio_room_or_404(room_id)
    except Http404:
        return JsonResponse({'status': 'error', 'message': 'Radio show not found.'}, status=404)

    access_cache = {}
    if not _can_access_owner_setting(user, room.host, 'who_can_radio', cache=access_cache):
        return JsonResponse({'status': 'error', 'message': 'You cannot view this radio show.'}, status=403)
    if _user_is_radio_blocked(room, user):
        return JsonResponse({'status': 'error', 'message': 'You are blocked from this radio show.'}, status=403)

    if request.method == 'GET':
        comments = [
            _serialize_radio_voice_comment(item)
            for item in LiveRadioVoiceComment.objects.filter(room=room).select_related('user').order_by('created_at')
        ]
        return JsonResponse({
            'status': 'success',
            'comments': comments,
            'comment_count': len(comments),
        })

    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Method not allowed.'}, status=405)

    if not _can_access_owner_setting(user, room.host, 'who_can_comment', cache=access_cache):
        return JsonResponse({'status': 'error', 'message': 'Voice comments are restricted on this show.'}, status=403)

    audio_file = request.FILES.get('audio') or request.FILES.get('voice_note')
    if not audio_file:
        return JsonResponse({'status': 'error', 'message': 'Only recorded voice comments are allowed.'}, status=400)

    ext = os.path.splitext(audio_file.name or '')[1].lower()
    ctype = (getattr(audio_file, 'content_type', '') or '').lower().split(';', 1)[0].strip()
    allowed_exts = {'.m4a', '.webm', '.weba', '.ogg', '.opus', '.mp3', '.wav', '.aac', '.mp4', '.3gp'}
    allowed_ctypes = {'video/webm', 'application/ogg', 'application/octet-stream', ''}
    if not ctype.startswith('audio/') and ctype not in allowed_ctypes and ext not in allowed_exts:
        return JsonResponse({'status': 'error', 'message': 'Unsupported audio format.'}, status=400)

    try:
        duration_seconds = max(0.0, float(request.POST.get('duration', 0) or 0))
    except (TypeError, ValueError):
        duration_seconds = 0.0

    created = LiveRadioVoiceComment.objects.create(
        room=room,
        user=user,
        audio_file=audio_file,
        duration_seconds=duration_seconds,
    )
    if room.host.user_id != user.user_id:
        try:
            _create_notification(
                user_id=room.host.user_id,
                display_id=user.user_id,
                related_id=str(room.id),
                notification_type='COMMENT',
                message=f'left a voice comment on your radio show "{room.title[:35]}".',
            )
        except Exception:
            pass

    comment_count = LiveRadioVoiceComment.objects.filter(room=room).count()
    return JsonResponse({
        'status': 'success',
        'comment': _serialize_radio_voice_comment(created),
        'comment_count': comment_count,
    })


def share_radio_show_api(request):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'POST required.'}, status=405)
    u_id = request.session.get('user_id')
    if not u_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
    sender = UserProfile.objects.filter(user_id=u_id).first()
    if not sender:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)

    try:
        data = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'status': 'error', 'message': 'Invalid JSON payload.'}, status=400)

    room_id = str(data.get('room_id') or '').strip()
    receiver_id = str(data.get('receiver_id') or '').strip()
    group_id = str(data.get('group_id') or '').strip()
    note = str(data.get('note') or '').strip()[:500]
    if not room_id or (not receiver_id and not group_id):
        return JsonResponse({'status': 'error', 'message': 'Radio show and destination chat or group are required.'}, status=400)

    try:
        room = _get_radio_room_or_404(room_id)
    except Http404:
        return JsonResponse({'status': 'error', 'message': 'Radio show not found.'}, status=404)

    access_cache = {}
    if not _can_access_owner_setting(sender, room.host, 'who_can_radio', cache=access_cache):
        return JsonResponse({'status': 'error', 'message': 'You cannot share this radio show.'}, status=403)
    if _user_is_radio_blocked(room, sender):
        return JsonResponse({'status': 'error', 'message': 'You cannot share this radio show.'}, status=403)
    if not _can_access_owner_setting(sender, room.host, 'who_can_share', cache=access_cache):
        return JsonResponse({'status': 'error', 'message': 'Sharing is disabled for this radio show.'}, status=403)

    open_url = f'/radio/open/{room.id}/'

    if group_id:
        try:
            group_oid = ObjectId(group_id)
        except (InvalidId, TypeError, ValueError):
            return JsonResponse({'status': 'error', 'message': 'Group not found.'}, status=404)
        group = Group.objects.filter(pk=group_oid).first()
        if not group:
            return JsonResponse({'status': 'error', 'message': 'Group not found.'}, status=404)
        if not group.members.filter(user_id=u_id).exists():
            return JsonResponse({'status': 'error', 'message': 'You are not a member of this group.'}, status=403)

        GroupMessage.objects.create(
            group=group,
            sender=sender,
            body=f'moon-radio:{room.id}',
        )
        if note:
            GroupMessage.objects.create(
                group=group,
                sender=sender,
                body=note,
            )
        return JsonResponse({
            'status': 'success',
            'group_id': str(group.id),
            'group_name': group.name,
            'chat_url': f'/group_chat/{group.id}/',
            'open_url': open_url,
            'message': f'Shared in {group.name}',
        })

    receiver = UserProfile.objects.filter(user_id=receiver_id).first()
    if not receiver:
        return JsonResponse({'status': 'error', 'message': 'Recipient not found.'}, status=404)
    if not _can_message_user(sender, receiver, cache=access_cache):
        return JsonResponse({'status': 'error', 'message': 'Messaging is unavailable for this user.'}, status=403)
    if not _can_access_owner_setting(receiver, room.host, 'who_can_radio', cache=access_cache) or _user_is_radio_blocked(room, receiver):
        return JsonResponse({'status': 'error', 'message': f'@{receiver.user_id} cannot access this radio show.'}, status=403)

    Message.objects.create(
        sender=sender,
        receiver=receiver,
        body=f'moon-radio:{room.id}',
    )
    if note:
        Message.objects.create(
            sender=sender,
            receiver=receiver,
            body=note,
        )
    if room.host.user_id != sender.user_id:
        try:
            _create_notification(
                user_id=room.host.user_id,
                display_id=sender.user_id,
                related_id=str(room.id),
                notification_type='POST_SHARE',
                message=f'shared your radio show with @{receiver.user_id}.',
            )
        except Exception:
            pass
    return JsonResponse({
        'status': 'success',
        'receiver_id': receiver.user_id,
        'chat_url': f'/personal_chat/{receiver.user_id}/',
        'open_url': open_url,
        'message': f'Shared with @{receiver.user_id}',
    })
from django.shortcuts import render, redirect, get_object_or_404
from .models import Product, UserProfile

from .models import Product

def market_view(request):
    u_id = request.session.get('user_id')
    if not u_id: return redirect('tm_enters')
    me = UserProfile.objects.get(user_id=u_id)

    # Product Launch logic
    if request.method == 'POST':
        seller_contact_phone = request.POST.get('seller_contact_phone', '').strip()
        if not _valid_market_contact_phone(seller_contact_phone):
            messages.error(request, 'Enter a valid seller contact phone number before launching your product.')
            return redirect('go_to_market')
        Product.objects.create(
            seller=me,
            name=request.POST.get('name'),
            price=request.POST.get('price'),
            description=request.POST.get('description'),
            seller_contact_phone=seller_contact_phone,
            image=request.FILES.get('image')
        )
        return redirect('go_to_market') # Page refresh

    items = list(Product.objects.filter(seller=me).order_by('-created_at'))
    orders_by_product = {}
    for order in MarketOrder.objects.filter(
        product__seller=me,
    ).exclude(buyer=me).select_related('buyer', 'product').prefetch_related('updates'):
        orders_by_product.setdefault(str(order.product_id), []).append(order)
    for item in items:
        item.market_orders = orders_by_product.get(str(item.pk), [])
    return render(request, 'core/TM market.html', {'items': items, 'me': me, 'market_url': f"{me.user_id}.market"})

def my_market_view(request):
    u_id = request.session.get('user_id')
    if not u_id: 
        return redirect('tm_enters')
        
    me = UserProfile.objects.get(user_id=u_id)

    if request.method == 'POST':
        seller_contact_phone = request.POST.get('seller_contact_phone', '').strip()
        if not _valid_market_contact_phone(seller_contact_phone):
            messages.error(request, 'Enter a valid seller contact phone number before launching your product.')
            return redirect('my_market')
        Product.objects.create(
            seller=me,
            name=request.POST.get('name'),
            price=request.POST.get('price'),
            description=request.POST.get('description'),
            seller_contact_phone=seller_contact_phone,
            image=request.FILES.get('image')
        )
        return redirect('my_market')

    # Ab yahan saare users ke products dikhenge
    items = Product.objects.all().order_by('-created_at')
    return render(request, 'core/TM my_market.html', {'items': items, 'me': me})

from django.shortcuts import render, redirect
from django.http import JsonResponse
from .models import UserProfile, UserPost
from django.views.decorators.csrf import csrf_exempt

@csrf_exempt
def create_post_view(request):
    u_id = request.session.get('user_id')
    if not u_id: 
        return JsonResponse({'status': 'error', 'message': 'Session expired'}, status=401)
    
    if request.method == 'POST':
        try:
            user_profile = UserProfile.objects.get(user_id=u_id)
            media_files = request.FILES.getlist('files') # Grid se multiple files
            post_type = request.POST.get('type', 'POST') # POST, STORY, or REEL

            media_files = request.FILES.getlist('files') or request.FILES.getlist('files[]')
            if not media_files:
                return JsonResponse({'status': 'error', 'message': 'Gallery is empty'})

            for media in media_files:
                # Extension check for Media Type
                ext = media.name.split('.')[-1].lower()
                final_type = 'video' if ext in ['mp4', 'mov', 'avi', 'mkv', 'webm'] else 'image'
                
                # Database entry with type detection
                UserPost.objects.create(
                    author=user_profile,
                    post_image=media,
                    media_type=final_type,
                    post_caption=f"Uploaded via Moon {post_type} mode",
                )
            
            return JsonResponse({'status': 'success'})

        except Exception as e:
            return JsonResponse({'status': 'error', 'message': str(e)}, status=500)
            
    return render(request, 'core/TM Post here anything.html')

from django.shortcuts import render, redirect
from django.http import JsonResponse
from .models import UserProfile

def tm_next_editor(request):
    # Sirf login check karo
    u_id = request.session.get('user_id')
    if not u_id:
        return redirect('tm_enters') # Agar login nahi hai toh login page par bhejo
        
    try:
        user = UserProfile.objects.get(user_id=u_id)
    except UserProfile.DoesNotExist:
        return redirect('tm_enters')

    # Provide temporary media URL if a temp file exists in session
    temp_post_url = None
    temp_post_type = None
    try:
        temp_path = request.session.get('temp_post_path')
        if temp_path:
            from django.conf import settings
            temp_post_url = settings.MEDIA_URL + temp_path
            ext = temp_path.split('.')[-1].lower()
            temp_post_type = 'video' if ext in ['mp4', 'mov', 'avi', 'mkv', 'webm'] else 'image'
    except Exception:
        temp_post_url = None

    return render(request, 'core/TM next.html', {'user': user, 'temp_post_url': temp_post_url, 'temp_post_type': temp_post_type})

def save_edited_post(request):
    if request.method == 'POST':
        image_data = request.POST.get('image') # Base64 data from canvas
        # Yahan image ko save karne ka logic
        return JsonResponse({'status': 'success', 'redirect_url': '/feed/'})
        
import uuid
from django.core.files.storage import default_storage

def go_to_editor(request):
    if request.method == 'POST':
        media_file = request.FILES.get('media') or request.FILES.get('files') or request.FILES.get('files[]')
        post_type = request.POST.get('type')

        if not media_file:
            return JsonResponse({'status': 'error', 'message': 'No media in request'}, status=400)

        # Ek unique ID banayein temporary file ke liye
        temp_id = str(uuid.uuid4())
        file_extension = media_file.name.split('.')[-1]
        file_path = f"temp_posts/{temp_id}.{file_extension}"

        # File ko media/temp_posts/ mein save karein
        path = default_storage.save(file_path, media_file)
        
        # Session mein save kar dein taaki next page ko pata chale
        request.session['temp_post_path'] = path
        request.session['temp_post_type'] = post_type or 'POST'

        return JsonResponse({'status': 'success', 'temp_id': temp_id})

from django.shortcuts import redirect, render
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_protect
from .models import Story, UserProfile

# 1. Preview View (Koi change nahi, bas ensure karo ye correct hai)
def tm_preview_selected(request):
    u_id = request.session.get('user_id')
    if not u_id:
        return redirect('tm_enters')
    user = UserProfile.objects.get(user_id=u_id)
    return render(request, 'core/TM preview_selected.html', {'user': user})

# 2. Save View (Fix: Session se user fetch karo)
@csrf_protect
def save_story_creative(request):
    # session mein user_id check karo agar login_required kaam nahi kar raha
    u_id = request.session.get('user_id')
    if not u_id:
        return JsonResponse({'status': 'error', 'message': 'User not authenticated'}, status=401)
    
    if request.method == 'POST':
        try:
            image_data = request.POST.get('image')
            format, imgstr = image_data.split(';base64,')
            ext = format.split('/')[-1]
            data = ContentFile(base64.b64decode(imgstr), name=f'story_{u_id}.{ext}')
            
            mentions_list = []
            if request.POST.get('mentions'):
                try:
                    mentions_list = json.loads(request.POST.get('mentions')) or []
                except:
                    mentions_list = []

            mentions_list = merge_mention_back_users(request, u_id, mentions_list)
            mentions_list = _normalize_story_mentions(u_id, mentions_list)

            request.session.pop('mention_back_users', None)

            user_profile = UserProfile.objects.get(user_id=u_id)
            
            story = Story.objects.create(
                author=user_profile,
                story_media=data,
                media_type='image',
                privacy=request.POST.get('privacy', 'public'),
                caption=request.POST.get('caption', ''),
                mentions=mentions_list
            )
            _copy_story_to_memories(story)
            _notify_story_mentions(story)
            return JsonResponse({'status': 'success'})
        except Exception as e:
            return JsonResponse({'status': 'error', 'message': str(e)}, status=500)
    return JsonResponse({'status': 'error'}, status=405)

import json
import re
from django.shortcuts import render
from .models import Post  # Apne Post model ka naam yahan confirm kar lein

def tm_go_ahead_view(request):
    temp_post_url = None
    temp_post_type = None
    try:
        temp_path = request.session.get('temp_post_path')
        if temp_path:
            from django.conf import settings
            temp_post_url = settings.MEDIA_URL + temp_path
            ext = temp_path.split('.')[-1].lower()
            temp_post_type = 'video' if ext in ['mp4', 'mov', 'avi', 'mkv', 'webm'] else 'image'
    except Exception:
        pass

    # 🟢 Database se real hashtags aur unka usage count nikalna
    hashtag_counts = {}
    try:
        # Saare posts ki captions check karke hashtags count karna
        all_posts = Post.objects.all()
        for post in all_posts:
            if hasattr(post, 'caption') and post.caption:
                found_tags = re.findall(r'#\w+', post.caption)
                for tag in found_tags:
                    tag_lower = tag.lower()
                    hashtag_counts[tag_lower] = hashtag_counts.get(tag_lower, 0) + 1
    except Exception:
        pass

    # Sort hashtags by highest usage count
    sorted_tags = sorted(hashtag_counts.items(), key=lambda x: x[1], reverse=True)
    real_hashtags = [
        {'tag': tag, 'count': f"{count} post{'s' if count > 1 else ''}"} 
        for tag, count in sorted_tags
    ]
    real_hashtags_json = json.dumps(real_hashtags)

    context = {
        'temp_post_url': temp_post_url,
        'temp_post_type': temp_post_type,
        'real_hashtags_json': real_hashtags_json
    }
    return render(request, 'core/TM go ahead.html', context)

import base64
import json
from django.http import JsonResponse
from django.core.files.base import ContentFile
from .models import UserPost, UserProfile

def save_final_post(request):
    if request.method == 'POST':
        u_id = request.session.get('user_id')
        if not u_id:
            return JsonResponse({'status': 'error', 'message': 'Session expired. Login again.'}, status=401)
            
        try:
            current_user = UserProfile.objects.get(user_id=u_id)
            
            # Fetch strings directly from client data packet payload
            raw_image_data = request.POST.get('image_data')
            caption_text = request.POST.get('caption')
            location_text = request.POST.get('location')
            music_text = request.POST.get('music')
            allow_stars = request.POST.get('allow_stars', 'true').strip().lower() in {
                'true', '1', 'on', 'yes',
            }

            # If a temp file exists in session (uploaded earlier), finalize that
            temp_path = request.session.get('temp_post_path')
            if temp_path:
                try:
                    # Move temp file into permanent user posts directory
                    file_ext = temp_path.split('.')[-1].lower()
                    new_filename = f"user_timeline_posts/{current_user.user_id}_{uuid.uuid4()}.{file_ext}"
                    with default_storage.open(temp_path, 'rb') as f:
                        saved_path = default_storage.save(new_filename, f)

                    # Delete temp
                    try:
                        default_storage.delete(temp_path)
                    except Exception:
                        pass

                    media_type = 'video' if file_ext in ['mp4', 'mov', 'avi', 'mkv', 'webm'] else 'image'

                    UserPost.objects.create(
                        author=current_user,
                        post_caption=caption_text.strip() if caption_text else "",
                        post_location=location_text.strip() if location_text else "",
                        post_music=music_text if music_text else "",
                        post_image=saved_path,
                        media_type=media_type,
                        allow_stars=allow_stars,
                    )

                    # Clear session temp keys
                    try:
                        del request.session['temp_post_path']
                        del request.session['temp_post_type']
                    except Exception:
                        pass

                    return JsonResponse({'status': 'success', 'message': 'Post beamed live into orbit timeline!'})
                except Exception as move_err:
                    return JsonResponse({'status': 'error', 'message': f"Finalizing temp file failed: {str(move_err)}"}, status=500)

            # Otherwise expect base64 image data from canvas
            if not raw_image_data:
                return JsonResponse({'status': 'error', 'message': 'Image data payload missing!'}, status=400)

            # 🚨 BASE64 IMAGE DECODER ENGINE: Converts data URL to real file
            try:
                if "base64," in raw_image_data:
                    format, imgstr = raw_image_data.split('base64,')
                else:
                    imgstr = raw_image_data
                
                # Content file extraction mapping
                image_file = ContentFile(base64.b64decode(imgstr), name=f"post_{u_id}.jpg")
            except Exception as decode_error:
                return JsonResponse({'status': 'error', 'message': f"Image decoding failed: {str(decode_error)}"}, status=400)

            # 🚨 DATABASE DATA MAPPING SYNCHRONIZATION
            UserPost.objects.create(
                author=current_user,
                post_caption=caption_text.strip() if caption_text else "",
                post_location=location_text.strip() if location_text else "",
                post_music=music_text if music_text else "",
                post_image=image_file,
                media_type='image',
                allow_stars=allow_stars,
            )

            return JsonResponse({'status': 'success', 'message': 'Post beamed live into orbit timeline!'})

        except UserProfile.DoesNotExist:
            return JsonResponse({'status': 'error', 'message': 'User profile context not found'}, status=404)
        except Exception as server_crash:
            print(f"🔥 Critical UserPost Crash: {str(server_crash)}")
            return JsonResponse({'status': 'error', 'message': str(server_crash)}, status=500)

    return JsonResponse({'status': 'error', 'message': 'Protocol type rejected.'}, status=405)

# 3. Authentication Views (Login/Signup)
@csrf_exempt
def user_login_view(request):
    if request.method == 'POST':
        try:
            data = json.loads(request.body.decode('utf-8'))
            username = data.get('username')
            password = data.get('password')
            remember_me = data.get('remember_me', False)

            hashed_password = hash_password(password)
            user = UserProfile.objects.get(user_id=username, password=hashed_password)
            
            _activate_user_session(request, user, persistent=True)
            return JsonResponse({'status': 'success'})
        except UserProfile.DoesNotExist:
            return JsonResponse({'status': 'error', 'message': 'Invalid credentials'}, status=401)
    return JsonResponse({'status': 'error'}, status=405)

@csrf_exempt
def check_userid_view(request):
    if request.method == 'POST':
        data = json.loads(request.body.decode('utf-8'))
        user_id = data.get('user_id')
        is_unique = not UserProfile.objects.filter(user_id=user_id).exists()
        return JsonResponse({'is_unique': is_unique})
    return JsonResponse({'status': 'error'}, status=405)

@csrf_exempt
def user_signup_view(request):
    if request.method == 'POST':
        try:
            # 1. Password Hashing
            raw_password = request.POST.get('password')
            # Pakka karein ki hash_password function upar define hai
            hashed_password = hash_password(raw_password) if raw_password else ""

            # 2. Email and Phone (MongoDB null/undefined fix)
            email = request.POST.get('email_address')
            phone = request.POST.get('phone_number')

            # 3. User Instance Creation
            new_user = UserProfile(
                first_name=request.POST.get('first_name', ""),
                last_name=request.POST.get('last_name', ""),
                user_id=request.POST.get('user_id', ""),
                password=hashed_password,
                contact_method=request.POST.get('contact_method', ""),
                phone_number=phone if (phone and phone != "undefined") else None,
                email_address=email if (email and email != "undefined") else None,
                dob=request.POST.get('dob'),
                gender=request.POST.get('gender', ""),
                user_expectation=request.POST.get('user_expectation', ""),
                address_line_1=request.POST.get('address_line_1', ""),
                city=request.POST.get('city', ""),
                zip_code=request.POST.get('zip_code', ""),
                country=request.POST.get('country', "")
            )

            # 4. Profile Picture & Default 'Me' Logic 🟢
            profile_pic = request.FILES.get('profile_picture')
            
            if profile_pic:
                # Agar user ne gallery se photo select ki hai
                new_user.profile_picture = profile_pic
            else:
                # 🟢 Default 'Me' image set karein (Media folder ke relative path)
                # Pakka karein ki file is path par hai: media/profile_pics/me.png
                # views.py mein line 396 ke aas-pass ye badlav karein
                if profile_pic:
                    new_user.profile_picture = profile_pic
                else:
                    # 🟢 Ise 'None' rakhein, string path mat dein
                    new_user.profile_picture = None

            # 5. Database Storage & Session
            new_user.save()
            _activate_user_session(request, new_user, persistent=True)
            pic_url = (
                new_user.profile_picture.url
                if new_user.profile_picture
                else '/static/TMimage1/dd.png'
            )

            return JsonResponse({
                'status': 'success',
                'message': 'Account created with profile picture',
                'user_id': new_user.user_id,
                'full_name': f'{new_user.first_name} {new_user.last_name}'.strip(),
                'profile_picture': pic_url,
            })

        except Exception as e:
            # Error hone par message return karein taaki debug kar sakein
            return JsonResponse({'status': 'error', 'message': str(e)}, status=400)

    return JsonResponse({'status': 'error', 'message': 'Invalid Method'}, status=405)

def _clean_contact_value(value):
    clean = str(value or '').strip()
    if clean.lower() in ('undefined', 'none', 'null'):
        return ''
    return clean


def _first_valid_contact(*values):
    for value in values:
        clean = _clean_contact_value(value)
        if clean:
            return clean
    return ''


def _get_profile_recovery_contacts(profile):
    private_details = getattr(profile, 'private_personal_details', None) or {}
    if not isinstance(private_details, dict):
        private_details = {}
    email = _first_valid_contact(
        getattr(profile, 'email_address', None),
        getattr(profile, 'email', None),
        private_details.get('email'),
    )
    phone = _first_valid_contact(
        getattr(profile, 'phone_number', None),
        getattr(profile, 'phone', None),
        getattr(profile, 'owner_phone', None),
        private_details.get('phone'),
    )
    return email, phone


def _phone_match_keys(raw_phone):
    compact = re.sub(r'[\s().-]', '', _clean_contact_value(raw_phone))
    digits = re.sub(r'\D', '', compact)
    if len(digits) < 7:
        return set()
    keys = {compact, digits}
    if len(digits) >= 10:
        keys.add(digits[-10:])
    return keys


def _normalize_phone_e164(raw_phone, country=''):
    cleaned = re.sub(r'[ ()-]', '', _clean_contact_value(raw_phone))
    if not cleaned:
        return ''
    if cleaned.startswith('00'):
        cleaned = '+' + cleaned[2:]
    if re.fullmatch(r'\+[1-9]\d{7,14}', cleaned):
        return cleaned
    if cleaned.startswith('+'):
        return ''
    digits = re.sub(r'\D', '', cleaned)
    if not digits:
        return ''
    country_key = str(country or '').strip().lower()
    country_dial = {
        'india': '+91',
        'in': '+91',
        'usa': '+1',
        'us': '+1',
        'united states': '+1',
        'uk': '+44',
        'gb': '+44',
        'united kingdom': '+44',
    }
    if len(digits) == 11 and digits.startswith('0') and country_key in ('india', 'in', '') and digits[1] in '6789':
        return f'+91{digits[1:]}'
    if len(digits) == 10:
        if country_key in country_dial:
            return f'{country_dial[country_key]}{digits}'
        if not country_key and digits[0] in '6789':
            return f'+91{digits}'
    if len(digits) == 12 and digits.startswith('91') and digits[2] in '6789':
        return f'+{digits}'
    return ''


def _resolve_reset_user(raw_identifier):
    u_id = raw_identifier.strip().lstrip('@')
    user = UserProfile.objects.filter(user_id=u_id).first()
    if user is not None:
        return user, 'user_id'

    normalized_id = u_id.casefold()
    is_phone_query = bool(re.fullmatch(r'\+?[\d\s().-]{7,20}', u_id))
    input_phone_keys = _phone_match_keys(u_id) if is_phone_query else set()

    id_match = None
    email_match = None
    phone_match = None
    for profile in UserProfile.objects.all():
        if id_match is None:
            if (getattr(profile, 'user_id', None) or '').strip().casefold() == normalized_id or any(
                isinstance(former_id, str) and former_id.strip().casefold() == normalized_id
                for former_id in (getattr(profile, 'former_user_ids', None) or [])
            ):
                id_match = profile
                break

        private_details = getattr(profile, 'private_personal_details', None) or {}
        if not isinstance(private_details, dict):
            private_details = {}

        if email_match is None:
            email_candidates = (
                getattr(profile, 'email_address', None),
                getattr(profile, 'email', None),
                private_details.get('email'),
            )
            if any(_clean_contact_value(cand).casefold() == normalized_id for cand in email_candidates):
                email_match = profile

        if phone_match is None and input_phone_keys:
            phone_candidates = (
                getattr(profile, 'phone_number', None),
                getattr(profile, 'phone', None),
                getattr(profile, 'owner_phone', None),
                private_details.get('phone'),
            )
            if any(_phone_match_keys(cand) & input_phone_keys for cand in phone_candidates):
                phone_match = profile

    if id_match is not None:
        return id_match, 'user_id'
    if email_match is not None:
        return email_match, 'email'
    if phone_match is not None:
        return phone_match, 'phone'
    return None, ''


def _mask_email(email_value):
    clean = (email_value or '').strip()
    if '@' not in clean:
        return '***'
    local, domain = clean.split('@', 1)
    prefix = local[:2] if len(local) >= 2 else local[:1]
    return f'{prefix}***@{domain}'


def _has_email_delivery_config():
    brevo_key = str(getattr(settings, 'BREVO_API_KEY', '') or '').strip()
    resend_key = str(getattr(settings, 'RESEND_API_KEY', '') or '').strip()
    webhook_url = str(getattr(settings, 'EMAIL_WEBHOOK_URL', '') or '').strip()
    smtp_user = str(getattr(settings, 'EMAIL_HOST_USER', '') or '').strip()
    smtp_pass = str(getattr(settings, 'EMAIL_HOST_PASSWORD', '') or '').strip()
    from_email = str(getattr(settings, 'DEFAULT_FROM_EMAIL', '') or smtp_user or '').strip()
    if brevo_key or resend_key or webhook_url:
        return True
    return bool(smtp_user and smtp_pass and from_email)


def _has_sms_delivery_config():
    twilio_sid = str(getattr(settings, 'TWILIO_ACCOUNT_SID', '') or '').strip()
    twilio_token = str(getattr(settings, 'TWILIO_AUTH_TOKEN', '') or '').strip()
    twilio_phone = str(getattr(settings, 'TWILIO_PHONE_NUMBER', '') or '').strip()
    verify_sid = str(getattr(settings, 'TWILIO_VERIFY_SERVICE_SID', '') or '').strip()
    sms_webhook = str(getattr(settings, 'SMS_WEBHOOK_URL', '') or '').strip()
    if twilio_sid and twilio_token and (verify_sid or twilio_phone):
        return True
    return bool(sms_webhook)


def _post_otp_webhook(webhook_url, body_obj, webhook_secret='', service_name='Webhook'):
    import urllib.request

    payload = dict(body_obj)
    if webhook_secret:
        payload['secret'] = webhook_secret
    req = urllib.request.Request(
        webhook_url,
        data=json.dumps(payload).encode('utf-8'),
        headers={'Content-Type': 'application/json'},
        method='POST',
    )
    with urllib.request.urlopen(req, timeout=12) as resp:
        if not (200 <= resp.status < 300):
            raise RuntimeError(f'{service_name} returned status {resp.status}')
        raw_body = resp.read()
        if raw_body:
            try:
                parsed = json.loads(raw_body.decode('utf-8', errors='replace'))
            except (json.JSONDecodeError, TypeError):
                parsed = None
            if isinstance(parsed, dict) and (parsed.get('ok') is False or parsed.get('status') == 'error'):
                raise RuntimeError(parsed.get('message') or f'{service_name} rejected request')
    return True


def _send_reset_email(to_email, subject, message, otp=''):
    import urllib.request

    from_email = (
        str(getattr(settings, 'DEFAULT_FROM_EMAIL', '') or '').strip()
        or str(getattr(settings, 'EMAIL_HOST_USER', '') or '').strip()
        or 'noreply@themoon.app'
    )
    brevo_key = str(getattr(settings, 'BREVO_API_KEY', '') or '').strip()
    resend_key = str(getattr(settings, 'RESEND_API_KEY', '') or '').strip()
    webhook_url = str(getattr(settings, 'EMAIL_WEBHOOK_URL', '') or '').strip()
    webhook_secret = str(getattr(settings, 'EMAIL_WEBHOOK_SECRET', '') or '').strip()

    if brevo_key:
        payload = json.dumps({
            'sender': {'name': 'The Moon', 'email': from_email},
            'to': [{'email': to_email}],
            'subject': subject,
            'textContent': message,
        }).encode('utf-8')
        req = urllib.request.Request(
            'https://api.brevo.com/v3/smtp/email',
            data=payload,
            headers={
                'api-key': brevo_key,
                'Content-Type': 'application/json',
                'Accept': 'application/json',
            },
            method='POST',
        )
        with urllib.request.urlopen(req, timeout=12) as resp:
            if not (200 <= resp.status < 300):
                raise RuntimeError(f'Brevo API returned status {resp.status}')
        return True

    if resend_key:
        sender_addr = from_email if from_email != 'noreply@themoon.app' else 'The Moon <onboarding@resend.dev>'
        payload = json.dumps({
            'from': sender_addr,
            'to': [to_email],
            'subject': subject,
            'text': message,
        }).encode('utf-8')
        req = urllib.request.Request(
            'https://api.resend.com/emails',
            data=payload,
            headers={
                'Authorization': f'Bearer {resend_key}',
                'Content-Type': 'application/json',
            },
            method='POST',
        )
        with urllib.request.urlopen(req, timeout=12) as resp:
            if not (200 <= resp.status < 300):
                raise RuntimeError(f'Resend API returned status {resp.status}')
        return True

    if webhook_url:
        return _post_otp_webhook(
            webhook_url,
            {'to': to_email, 'subject': subject, 'message': message, 'otp': otp},
            webhook_secret=webhook_secret,
            service_name='Email webhook',
        )

    sent = send_mail(subject, message, from_email, [to_email])
    return sent == 1


def _send_reset_sms(phone, otp):
    """Deliver password reset OTP over Twilio Verify, Twilio SMS, or HTTPS SMS webhook."""
    twilio_account_sid = str(getattr(settings, 'TWILIO_ACCOUNT_SID', '') or '').strip()
    twilio_auth_token = str(getattr(settings, 'TWILIO_AUTH_TOKEN', '') or '').strip()
    verify_service_sid = str(getattr(settings, 'TWILIO_VERIFY_SERVICE_SID', '') or '').strip()
    sender = re.sub(r'[ ()-]', '', str(getattr(settings, 'TWILIO_PHONE_NUMBER', '') or '').strip())
    sms_webhook_url = str(getattr(settings, 'SMS_WEBHOOK_URL', '') or '').strip()
    sms_webhook_secret = str(getattr(settings, 'SMS_WEBHOOK_SECRET', '') or '').strip()

    if twilio_account_sid and twilio_auth_token and verify_service_sid:
        try:
            twilio_client = Client(twilio_account_sid, twilio_auth_token)
            twilio_client.verify.v2.services(verify_service_sid).verifications.create(
                to=phone,
                channel='sms',
            )
            return '__TWILIO_VERIFY__', None
        except Exception as error:
            error_code = getattr(error, 'code', None)
            logging.getLogger(__name__).exception(
                'Password reset Twilio Verify delivery failed (Twilio code=%s, status=%s)',
                error_code,
                getattr(error, 'status', None),
            )
            return None, JsonResponse(
                {'status': 'error', 'message': _twilio_error_user_message(error_code), 'twilio_error_code': error_code},
                status=502,
            )

    if twilio_account_sid and twilio_auth_token and sender:
        if not re.fullmatch(r'\+[1-9]\d{7,14}', sender):
            return None, JsonResponse(
                {'status': 'error', 'message': 'Twilio sender number must use E.164 format'},
                status=503,
            )
        try:
            twilio_client = Client(twilio_account_sid, twilio_auth_token)
            twilio_client.messages.create(
                body=f"Your Moon Reset Code is: {otp}",
                from_=sender,
                to=phone,
            )
            return otp, None
        except Exception as error:
            error_code = getattr(error, 'code', None)
            logging.getLogger(__name__).exception(
                'Password reset SMS delivery failed (Twilio code=%s, status=%s)',
                error_code,
                getattr(error, 'status', None),
            )
            return None, JsonResponse(
                {'status': 'error', 'message': _twilio_error_user_message(error_code), 'twilio_error_code': error_code},
                status=502,
            )

    if sms_webhook_url:
        try:
            _post_otp_webhook(
                sms_webhook_url,
                {'to': phone, 'message': f"Your Moon Reset Code is: {otp}", 'otp': otp},
                webhook_secret=sms_webhook_secret,
                service_name='SMS webhook',
            )
            return otp, None
        except Exception:
            logging.getLogger(__name__).exception('Password reset SMS webhook failed')
            return None, JsonResponse(
                {'status': 'error', 'message': 'SMS OTP could not be sent. Check SMS gateway settings.'},
                status=502,
            )

    return None, JsonResponse(
        {'status': 'error', 'message': 'SMS recovery is not configured. Contact support.'},
        status=503,
    )


def _build_reset_proof_token(user_pk, reset_token):
    token_digest = hashlib.sha256(str(reset_token or '').encode('utf-8')).hexdigest()[:16]
    return signing.dumps({'pk': str(user_pk), 'tok': token_digest}, salt='moon-password-reset-proof')


def _verify_reset_proof_token(proof_token, user_pk, reset_token):
    if not isinstance(proof_token, str) or not proof_token.strip() or not reset_token:
        return False
    try:
        payload = signing.loads(proof_token.strip(), salt='moon-password-reset-proof', max_age=600)
    except signing.BadSignature:
        return False
    if not isinstance(payload, dict):
        return False
    expected_digest = hashlib.sha256(str(reset_token).encode('utf-8')).hexdigest()[:16]
    return payload.get('pk') == str(user_pk) and payload.get('tok') == expected_digest


def _twilio_error_user_message(error_code):
    if error_code == 572006:
        return (
            'Your Twilio trial account cannot send custom OTP text. '
            'Upgrade Twilio or use a supported predefined template.'
        )
    if error_code == 21608:
        return 'This Twilio trial account can only send SMS to verified phone numbers. Verify your number in Twilio or upgrade.'
    if error_code == 21408:
        return 'SMS permission for this country is disabled in Twilio Geo Permissions.'
    if error_code in (21606, 21659, 21212):
        return 'Configured Twilio From number is not an active SMS-capable number on this Twilio account.'
    if error_code == 20003:
        return 'Invalid Twilio credentials configured on server.'
    if error_code:
        return f'Twilio error code {error_code}. Check the Twilio console.'
    return 'SMS delivery failed. Check the server log and Twilio console.'


# 4. Final 4-Step Reset Password Logic
@csrf_exempt
def reset_password_request_view(request):
    if request.method != 'POST':
        return render(request, 'core/TM reset.html')

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'status': 'error', 'message': 'Invalid request data'}, status=400)
    if not isinstance(data, dict):
        return JsonResponse({'status': 'error', 'message': 'Invalid request data'}, status=400)

    action = data.get('action')
    u_id = data.get('user_id')
    if not isinstance(u_id, str) or not u_id.strip():
        return JsonResponse({'status': 'error', 'message': 'Enter your User ID, Email, or Phone'}, status=400)

    user, matched_by = _resolve_reset_user(u_id)
    if user is None:
        return JsonResponse({'status': 'error', 'message': 'Account not found for that User ID, Email, or Phone'}, status=404)

    email, raw_phone = _get_profile_recovery_contacts(user)
    normalized_phone = _normalize_phone_e164(raw_phone, getattr(user, 'country', ''))
    phone_display = normalized_phone or raw_phone

    try:
        if action == 'check_id':
            if email or phone_display:
                masked_email = _mask_email(email) if email else ''
                masked_phone = f"******{phone_display[-4:]}" if phone_display else ''
                method = 'sms' if (matched_by == 'phone' and phone_display) else ('email' if email else 'sms')
                payload = {
                    'status': 'success',
                    'method': method,
                    'matched_by': matched_by,
                    'has_email': bool(email),
                    'has_sms': bool(phone_display),
                }
                if masked_email:
                    payload['masked_email'] = masked_email
                if masked_phone:
                    payload['masked_phone'] = masked_phone
                return JsonResponse(payload)
            else:
                logging.getLogger(__name__).warning(
                    'Password reset blocked because the account has no recovery contact'
                )
                return JsonResponse(
                    {
                        'status': 'error',
                        'message': 'Account found, but no recovery email or phone is saved. Contact support.',
                    },
                    status=400,
                )

        elif action == 'send_otp':
            method = data.get('method')
            request.session.pop('password_reset_verified_user_id', None)
            otp = str(random.randint(100000, 999999))

            if method == 'email':
                if not email:
                    return JsonResponse({'status': 'error', 'message': 'No email address is available'}, status=400)
                if not _has_email_delivery_config():
                    return JsonResponse(
                        {'status': 'error', 'message': 'Email recovery is not configured. Contact support.'},
                        status=503,
                    )
                subject = 'THE MOON - Reset Code'
                message = f"Your MoonWay password reset code is: {otp}\nThis code expires in 10 minutes."
                try:
                    delivered = _send_reset_email(email, subject, message, otp=otp)
                except Exception:
                    logging.getLogger(__name__).exception('Password reset email delivery failed')
                    return JsonResponse(
                        {'status': 'error', 'message': 'Email could not be sent. Check SMTP or email API settings.'},
                        status=502,
                    )
                if not delivered:
                    return JsonResponse(
                        {'status': 'error', 'message': 'Email OTP could not be sent. Check SMTP or email API settings.'},
                        status=502,
                    )

            elif method == 'sms':
                if not raw_phone:
                    return JsonResponse({'status': 'error', 'message': 'No phone number is available'}, status=400)
                phone = normalized_phone
                if not phone:
                    return JsonResponse(
                        {'status': 'error', 'message': 'Phone number must include its country code (E.164 format)'},
                        status=400,
                    )
                if not _has_sms_delivery_config():
                    return JsonResponse(
                        {'status': 'error', 'message': 'SMS recovery is not configured. Contact support.'},
                        status=503,
                    )
                token_value, error_response = _send_reset_sms(phone, otp)
                if error_response is not None:
                    return error_response
                otp = token_value
            else:
                return JsonResponse({'status': 'error', 'message': 'Invalid recovery method'}, status=400)

            user.reset_password_token = otp
            user.otp_created_at = timezone.now()
            user.save()
            return JsonResponse({'status': 'success'})

        elif action == 'verify_otp':
            input_otp = data.get('otp')
            now_dt = timezone.now()
            otp_created = _coerce_aware_dt(user.otp_created_at, None) if user.otp_created_at else None
            if not isinstance(input_otp, str) or not input_otp.strip() or not user.reset_password_token or otp_created is None:
                return JsonResponse({'status': 'error', 'message': 'Invalid OTP!'}, status=400)

            if (now_dt - otp_created).total_seconds() > 600:
                return JsonResponse({'status': 'error', 'message': 'OTP has expired!'}, status=400)

            clean_input_otp = input_otp.strip()
            if user.reset_password_token == '__TWILIO_VERIFY__':
                verify_service_sid = str(getattr(settings, 'TWILIO_VERIFY_SERVICE_SID', '') or '').strip()
                twilio_account_sid = str(getattr(settings, 'TWILIO_ACCOUNT_SID', '') or '').strip()
                twilio_auth_token = str(getattr(settings, 'TWILIO_AUTH_TOKEN', '') or '').strip()
                if not (twilio_account_sid and twilio_auth_token and verify_service_sid and normalized_phone):
                    return JsonResponse({'status': 'error', 'message': 'SMS verification is not available.'}, status=503)
                try:
                    twilio_client = Client(twilio_account_sid, twilio_auth_token)
                    check_result = twilio_client.verify.v2.services(verify_service_sid).verification_checks.create(
                        to=normalized_phone,
                        code=clean_input_otp,
                    )
                    if getattr(check_result, 'status', '') != 'approved':
                        return JsonResponse({'status': 'error', 'message': 'Invalid OTP!'}, status=400)
                except Exception:
                    logging.getLogger(__name__).exception('Twilio Verify check failed')
                    return JsonResponse({'status': 'error', 'message': 'Invalid OTP!'}, status=400)
            elif user.reset_password_token != clean_input_otp:
                return JsonResponse({'status': 'error', 'message': 'Invalid OTP!'}, status=400)

            request.session['password_reset_verified_user_id'] = str(user.pk)
            return JsonResponse({
                'status': 'success',
                'reset_proof': _build_reset_proof_token(user.pk, user.reset_password_token),
            })

        elif action == 'reset_now':
            has_session_proof = request.session.get('password_reset_verified_user_id') == str(user.pk)
            has_signed_proof = _verify_reset_proof_token(
                data.get('reset_proof'),
                user.pk,
                user.reset_password_token,
            )
            if not (has_session_proof or has_signed_proof):
                return JsonResponse({'status': 'error', 'message': 'Verify the OTP before resetting your password'}, status=403)
            password = data.get('new_password')
            if not isinstance(password, str) or len(password) < 6:
                return JsonResponse({'status': 'error', 'message': 'Password must be at least 6 characters'}, status=400)
            now_dt = timezone.now()
            otp_created = _coerce_aware_dt(user.otp_created_at, None) if user.otp_created_at else None
            if otp_created is None or (now_dt - otp_created).total_seconds() > 600:
                request.session.pop('password_reset_verified_user_id', None)
                return JsonResponse({'status': 'error', 'message': 'OTP has expired!'}, status=400)
            user.password = hash_password(password)
            user.reset_password_token = ''
            user.otp_created_at = None
            user.save()
            PasswordChangeHistory.objects.create(user=user)
            request.session.pop('password_reset_verified_user_id', None)
            return JsonResponse({'status': 'success'})
    except Exception:
        logging.getLogger(__name__).exception('Password reset request failed')
        return JsonResponse({'status': 'error', 'message': 'Password reset could not be completed'}, status=500)

    return JsonResponse({'status': 'error', 'message': 'Invalid action'}, status=400)


def mark_all_read(request):
    Notification.objects.filter(user_id='user123', is_read=False).update(is_read=True)
    return JsonResponse({'status': 'success'})


_NOTIF_SIGNING_SALT = 'moon-notif-sync'


def _resolve_notification_user(request):
    header_token = (request.META.get('HTTP_X_MOON_NOTIF_TOKEN') or '').strip()
    if header_token:
        try:
            payload = signing.loads(header_token, salt=_NOTIF_SIGNING_SALT, max_age=60 * 60 * 24 * 365)
            uid = str((payload or {}).get('uid') or '').strip()
            if uid:
                return UserProfile.objects.filter(user_id=uid).first()
        except signing.BadSignature:
            pass
    session = getattr(request, 'session', None)
    u_id = session.get('user_id') if session is not None else None
    if not u_id:
        return None
    return UserProfile.objects.filter(user_id=u_id).first()


def notification_sync_token_api(request):
    session = getattr(request, 'session', None)
    u_id = session.get('user_id') if session is not None else None
    if not u_id:
        return JsonResponse({'status': 'anon', 'authenticated': False})
    me = UserProfile.objects.filter(user_id=u_id).first()
    if not me:
        return JsonResponse({'status': 'anon', 'authenticated': False})
    token = signing.dumps({'uid': me.user_id}, salt=_NOTIF_SIGNING_SALT)
    return JsonResponse({
        'status': 'success',
        'authenticated': True,
        'user_id': me.user_id,
        'token': token,
    })


def _coerce_aware_dt(dt, fallback_now):
    if dt is None:
        return fallback_now
    if timezone.is_naive(dt):
        return timezone.make_aware(dt, timezone.get_current_timezone())
    return dt


def live_notifications_feed_api(request):
    me = _resolve_notification_user(request)
    if not me:
        return JsonResponse({'status': 'error', 'message': 'Authentication required.'}, status=401)

    now = timezone.now()
    hidden_partner_ids = set()
    for hidden_chat in HiddenPersonalChat.objects.filter(Q(owner=me) | Q(partner=me)).select_related('owner', 'partner'):
        partner = hidden_chat.partner if hidden_chat.owner.user_id == me.user_id else hidden_chat.owner
        if partner:
            hidden_partner_ids.add(partner.user_id)

    recent_notifs = list(
        Notification.objects.filter(user_id=me.user_id).order_by('-created_at')[:30]
    )
    unread_notifs = [n for n in recent_notifs if not getattr(n, 'is_read', False)]

    recent_msgs = list(
        Message.objects.filter(receiver=me).select_related('sender').order_by('-timestamp')[:25]
    )
    unread_msgs = [m for m in recent_msgs if not getattr(m, 'is_read', False)]

    combined = []
    for n in unread_notifs:
        created = _coerce_aware_dt(getattr(n, 'created_at', None), now)
        sender_label = (getattr(n, 'display_id', None) or '').strip()
        raw_msg = (getattr(n, 'message', None) or '').strip()
        if sender_label and raw_msg and not raw_msg.startswith('@'):
            body = f'@{sender_label} {raw_msg}'
        else:
            body = raw_msg or 'You have a new MoonWay notification.'
        title = f'@{sender_label}' if sender_label else 'The Moon'
        notif_type = getattr(n, 'notification_type', '') or ''
        related_sid = (getattr(n, 'sender_id', None) or '').strip()
        if notif_type == 'TRACK_ACCEPTED' and sender_label:
            target_url = f'/tm_profile/{sender_label}/'
        elif notif_type == 'LOGIN_APPROVAL' and related_sid:
            target_url = f'/login_approval/{related_sid}/'
        else:
            target_url = '/tm_notify/'
        combined.append({
            'id': f'notif:{n.id}',
            'kind': 'social',
            'title': title,
            'body': body[:180],
            'target_url': target_url,
            'age_seconds': max(0, int((now - created).total_seconds())),
            '_sort_ts': created,
        })

    for m in unread_msgs:
        sender_uid = m.sender.user_id if getattr(m, 'sender', None) else 'MoonWay'
        created = _coerce_aware_dt(getattr(m, 'timestamp', None), now)
        is_hidden_or_vanish = sender_uid in hidden_partner_ids or bool(getattr(m, 'vanish_on_seen', False))
        if is_hidden_or_vanish:
            body = 'Sent you a new message'
        elif getattr(m, 'voice_note', None):
            body = 'Sent a voice note'
        elif getattr(m, 'video_note', None):
            body = 'Sent a video note'
        elif getattr(m, 'post_media', None):
            body = 'Sent media in chat'
        else:
            raw_body = (getattr(m, 'body', None) or '').strip()
            if raw_body.startswith('moon-post:') or raw_body.startswith('/show_user_posts/'):
                body = 'Shared a post with you'
            elif raw_body.startswith('moon-voice:'):
                body = 'Shared a voice recording with you'
            elif raw_body.startswith('moon-radio:'):
                body = 'Shared a live radio show with you'
            elif raw_body.startswith('moon-story:'):
                story_parts = raw_body.split('\n', 1)
                body = (story_parts[1].strip() if len(story_parts) > 1 and story_parts[1].strip() else 'Replied to your story')[:140]
            elif raw_body.startswith('moon-story-reply:'):
                body = 'Replied to your story'
            elif raw_body.startswith('moon-profile:'):
                shared_uid = raw_body.split(':', 1)[1].strip()
                body = f'Shared @{shared_uid} profile with you' if shared_uid else 'Shared a profile with you'
            else:
                body = raw_body[:140] or 'Sent you a message'

        combined.append({
            'id': f'msg:{m.id}',
            'kind': 'message',
            'title': f'@{sender_uid}',
            'body': body,
            'target_url': f'/personal_chat/{sender_uid}/' if sender_uid != 'MoonWay' else '/chat_mate/',
            'age_seconds': max(0, int((now - created).total_seconds())),
            '_sort_ts': created,
        })

    group_unread_count = 0
    for grp in Group.objects.filter(members=me):
        read_state = GroupReadState.objects.filter(group=grp, user=me).first()
        last_read_at = _coerce_aware_dt(
            getattr(read_state, 'last_read_at', None)
            or getattr(grp, 'created_at', None)
            or (now - timedelta(hours=24)),
            now,
        )
        blocked_ids = set((getattr(grp, 'member_blocks', None) or {}).get(me.user_id, []))
        recent_gmsgs = list(
            GroupMessage.objects.filter(group=grp).select_related('sender').order_by('-timestamp')[:15]
        )
        for gm in recent_gmsgs:
            if getattr(gm, 'is_system', False):
                continue
            gm_sender = getattr(gm, 'sender', None)
            gm_uid = gm_sender.user_id if gm_sender else ''
            if not gm_uid or gm_uid == me.user_id or gm_uid in blocked_ids:
                continue
            gm_ts = _coerce_aware_dt(getattr(gm, 'timestamp', None), now)
            if gm_ts <= last_read_at:
                continue
            group_unread_count += 1
            gm_body = (getattr(gm, 'body', None) or '').strip()
            if gm_body.startswith('moon-post:') or '/show_user_posts/' in gm_body:
                gm_body = 'Shared a post in group'
            elif gm_body.startswith('moon-voice:'):
                gm_body = 'Shared a voice recording in group'
            elif gm_body.startswith('moon-radio:'):
                gm_body = 'Shared a live radio show in group'
            elif gm_body.startswith('moon-profile:'):
                shared_uid = gm_body.split(':', 1)[1].strip()
                gm_body = f'Shared @{shared_uid} profile in group' if shared_uid else 'Shared a profile in group'
            elif not gm_body:
                if getattr(gm, 'image', None):
                    gm_body = 'Sent media in group'
                elif getattr(gm, 'voice_note', None):
                    gm_body = 'Sent a voice note in group'
                elif getattr(gm, 'video_note', None):
                    gm_body = 'Sent a video note in group'
                else:
                    gm_body = 'Sent a message in group'
            grp_name = (getattr(grp, 'name', None) or 'Group').strip()
            combined.append({
                'id': f'grp:{gm.id}',
                'kind': 'message',
                'title': f'{grp_name} (@{gm_uid})',
                'body': gm_body[:160],
                'target_url': f'/group_chat/{grp.id}/',
                'age_seconds': max(0, int((now - gm_ts).total_seconds())),
                '_sort_ts': gm_ts,
            })

    try:
        open_cutoff = now - timedelta(hours=2)
        recent_open_msgs = list(
            OpenMessage.objects.filter(
                Q(visibility='custom', allowed_users=me)
                | Q(visibility='tracking', sender__in=me.following.all())
                | Q(visibility='trackers', sender__in=me.followers.all())
            ).exclude(sender=me).select_related('sender').distinct().order_by('-timestamp')[:10]
        )
        for om in recent_open_msgs:
            om_ts = _coerce_aware_dt(getattr(om, 'timestamp', None), now)
            if om_ts < open_cutoff:
                continue
            om_sender = getattr(om, 'sender', None)
            om_uid = om_sender.user_id if om_sender else 'MoonWay'
            combined.append({
                'id': f'open:{om.id}',
                'kind': 'message',
                'title': f'Open Chat (@{om_uid})',
                'body': (getattr(om, 'body', None) or 'New Open Chat message').strip()[:140],
                'target_url': '/open_chat/',
                'age_seconds': max(0, int((now - om_ts).total_seconds())),
                '_sort_ts': om_ts,
            })
    except Exception:
        pass

    combined.sort(key=lambda item: item['_sort_ts'], reverse=True)
    items = [
        {k: v for k, v in item.items() if k != '_sort_ts'}
        for item in combined[:15]
    ]
    return JsonResponse({
        'status': 'success',
        'user_id': me.user_id,
        'unread_count': len(unread_notifs) + len(unread_msgs) + group_unread_count,
        'items': items,
    })

@csrf_exempt
def toggle_follow_view(request):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Invalid Method'}, status=405)

    try:
        data = json.loads(request.body.decode('utf-8'))
        target_id = (data.get('target_user_id') or '').strip()
        my_id = request.session.get('user_id')

        if not my_id:
            return JsonResponse({'status': 'error', 'message': 'Login required'}, status=401)
        if not target_id or target_id == my_id:
            return JsonResponse({'status': 'error', 'message': 'Invalid target user.'}, status=400)

        me = UserProfile.objects.filter(user_id=my_id).first()
        target_user = UserProfile.objects.filter(user_id=target_id).first()
        if not me or not target_user:
            return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)

        is_blocked = (
            me.blocked_users.filter(pk=target_user.pk).exists()
            or target_user.blocked_users.filter(pk=me.pk).exists()
            or BlockList.objects.filter(
                Q(blocker=me, blocked=target_user) | Q(blocker=target_user, blocked=me)
            ).exists()
        )
        if is_blocked:
            return JsonResponse({'status': 'error', 'message': 'Action unavailable.'}, status=403)

        follow_query = follower_following.objects.filter(follower_id=my_id, following_id=target_id)
        pending_req_query = TrackRequest.objects.filter(requester_id=my_id, target_id=target_id)

        if follow_query.exists():
            follow_query.delete()
            pending_req_query.delete()
            action = 'unfollowed'
        elif pending_req_query.exists():
            pending_req_query.delete()
            action = 'cancelled'
        elif getattr(target_user, 'is_private', False):
            TrackRequest.objects.create(
                requester_id=my_id,
                target_id=target_id,
                status='pending',
            )
            action = 'requested'
        else:
            follower_following.objects.create(follower_id=my_id, following_id=target_id)
            action = 'followed'

        try:
            Notification.objects.filter(
                user_id=target_id,
                display_id=my_id,
                notification_type__in=['FOLLOW_ALERT', 'TRACK_REQUEST'],
            ).delete()
            if action == 'followed':
                _create_notification(
                    user_id=target_id,
                    display_id=my_id,
                    notification_type='FOLLOW_ALERT',
                    message='started following you!',
                )
            elif action == 'requested':
                _create_notification(
                    user_id=target_id,
                    display_id=my_id,
                    related_id=my_id,
                    notification_type='TRACK_REQUEST',
                    message='wants to track your private orbit! Tap Track Confirm to approve.',
                )
            elif action == 'unfollowed':
                _create_notification(
                    user_id=target_id,
                    display_id=my_id,
                    notification_type='UNFOLLOW_ALERT',
                    message='unfollowed you.',
                )
        except Exception as e:
            print(f"Notification error: {e}")

        is_follower_of_me = follower_following.objects.filter(follower_id=target_id, following_id=my_id).exists()
        incoming_request_pending = TrackRequest.objects.filter(requester_id=target_id, target_id=my_id).exists()
        new_count = follower_following.objects.filter(following_id=target_id).count()
        can_view_stats = (not bool(getattr(target_user, 'is_private', False))) or (action == 'followed')

        return JsonResponse({
            'status': 'success',
            'action': action,
            'count': new_count,
            'is_follower_of_me': is_follower_of_me,
            'incoming_request_pending': incoming_request_pending,
            'is_target_private': bool(getattr(target_user, 'is_private', False)),
            'can_view_stats': can_view_stats,
        })

    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@csrf_exempt
def respond_track_request_view(request):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Invalid Method'}, status=405)

    my_id = request.session.get('user_id')
    if not my_id:
        return JsonResponse({'status': 'error', 'message': 'Login required'}, status=401)

    try:
        data = json.loads(request.body.decode('utf-8'))
        requester_id = (data.get('requester_id') or '').strip()
        decision = (data.get('decision') or 'confirm').strip().lower()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'status': 'error', 'message': 'Invalid request.'}, status=400)

    if not requester_id or requester_id == my_id or decision not in {'confirm', 'decline'}:
        return JsonResponse({'status': 'error', 'message': 'Invalid decision or user.'}, status=400)

    requester = UserProfile.objects.filter(user_id=requester_id).first()
    if not requester:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)

    pending_qs = TrackRequest.objects.filter(requester_id=requester_id, target_id=my_id)
    already_following = follower_following.objects.filter(follower_id=requester_id, following_id=my_id).exists()

    if decision == 'decline':
        pending_qs.delete()
        Notification.objects.filter(
            user_id=my_id,
            display_id=requester_id,
            notification_type='TRACK_REQUEST',
        ).delete()
        return JsonResponse({
            'status': 'success',
            'action': 'declined',
            'followers_count': follower_following.objects.filter(following_id=my_id).count(),
        })

    if not pending_qs.exists() and not already_following:
        return JsonResponse({'status': 'error', 'message': 'Track request not found.'}, status=404)

    pending_qs.delete()
    if not already_following:
        follower_following.objects.create(follower_id=requester_id, following_id=my_id)

    Notification.objects.filter(
        user_id=my_id,
        display_id=requester_id,
        notification_type='TRACK_REQUEST',
    ).delete()
    Notification.objects.filter(
        user_id=requester_id,
        display_id=my_id,
        notification_type='TRACK_ACCEPTED',
    ).delete()
    _create_notification(
        user_id=requester_id,
        display_id=my_id,
        related_id=my_id,
        notification_type='TRACK_ACCEPTED',
        message='confirmed your track request! You can now view everything.',
    )

    i_follow_requester = follower_following.objects.filter(follower_id=my_id, following_id=requester_id).exists()
    i_requested_requester = TrackRequest.objects.filter(requester_id=my_id, target_id=requester_id).exists()
    followers_count = follower_following.objects.filter(following_id=my_id).count()

    return JsonResponse({
        'status': 'success',
        'action': 'confirmed',
        'i_follow_requester': i_follow_requester,
        'i_requested_requester': i_requested_requester,
        'requester_is_private': bool(getattr(requester, 'is_private', False)),
        'followers_count': followers_count,
    })
    
# views.py mein live_search function ko isse badlein
from django.http import JsonResponse
from .models import UserProfile
from django.db.models import Q
def live_search(request):
    query = request.GET.get('q', '').strip()
    my_id = request.session.get('user_id')
    
    if query:
        # UserID, First Name, ya Last Name me se kuch bhi match kare
        results = UserProfile.objects.filter(
            Q(user_id__icontains=query) | 
            Q(first_name__icontains=query) | 
            Q(last_name__icontains=query)
        ).exclude(user_id=my_id)[:10] # Khud ko search me mat dikhao
        
        user_list = []
        for u in results:
            # Profile picture fallback logic
            pic_url = '/static/TMimage1/dd.png'
            if u.profile_picture:
                pic_url = u.profile_picture.url
                
            user_list.append({
                'user_id': u.user_id,
                'full_name': f"{u.first_name} {u.last_name}",
                'profile_picture': pic_url
            })
        return JsonResponse({'results': user_list})
    
    return JsonResponse({'results': []})
import json
from django.shortcuts import render
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from bson import ObjectId  # 👈 1. ObjectId import karna zaroori hai
from .models import UserPost, UserProfile, Notification

@csrf_exempt
def toggle_like_view(request):
    if request.method == 'POST':
        u_id = request.session.get('user_id')
        if not u_id:
            return JsonResponse({'status': 'error', 'message': 'Session expired. Login again.'}, status=401)
            
        try:
            current_user = UserProfile.objects.get(user_id=u_id)
            
            data = json.loads(request.body)
            post_id = data.get('post_id')
            
            if not post_id:
                return JsonResponse({'status': 'error', 'message': 'Post ID token data missing.'}, status=400)
                
            try:
                post_object_id = ObjectId(str(post_id))
            except Exception:
                post_object_id = post_id

            post_obj = UserPost.objects.select_related('author').filter(id=post_object_id).first()
            if post_obj is None:
                return JsonResponse({'status': 'error', 'message': 'Post item not found in data registries.'}, status=404)

            access_cache = {}
            if not _can_access_owner_setting(current_user, post_obj.author, 'who_can_read', cache=access_cache):
                return JsonResponse(
                    {'status': 'error', 'message': 'You cannot view this post.'},
                    status=403,
                )
            if not _can_access_owner_setting(current_user, post_obj.author, 'who_can_like', cache=access_cache):
                return JsonResponse(
                    {'status': 'error', 'message': 'Likes are disabled for this post.'},
                    status=403,
                )
            
            like_record_exists = PostLike.objects.filter(
                post=post_obj,
                user=current_user,
            ).exists()
            many_to_many_like_exists = post_obj.likes.filter(
                pk=current_user.pk,
            ).exists()
            if like_record_exists or many_to_many_like_exists:
                post_obj.likes.remove(current_user)
                PostLike.objects.filter(
                    post=post_obj,
                    user=current_user,
                ).delete()
                liked_state = False
            else:
                post_obj.likes.add(current_user)
                PostLike.objects.get_or_create(post=post_obj, user=current_user)
                liked_state = True

            can_see_likes = _can_access_owner_setting(
                current_user,
                post_obj.author,
                'who_can_see_like',
                cache=access_cache,
            )
            likes_count = None
            if can_see_likes or (liked_state and current_user.user_id != post_obj.author.user_id):
                likes_count = _post_like_count(post_obj)

            if liked_state and current_user.user_id != post_obj.author.user_id:
                _create_notification(
                    user_id=post_obj.author.user_id,
                    display_id=current_user.user_id,
                    related_id=str(post_obj.id),
                    notification_type='POST_LIKE',
                    message='liked your post.',
                )
                if likes_count in CONTENT_MILESTONES:
                    _post_milestone_notification(post_obj, likes_count, 'likes')

            return JsonResponse({
                'status': 'success',
                'liked': liked_state,
                'likes_count': likes_count if can_see_likes else None,
            })
            
        except Exception as like_engine_crash:
            print(f"🔥 Critical Like Stream Failure Tracker: {str(like_engine_crash)}")
            return JsonResponse({'status': 'error', 'message': str(like_engine_crash)}, status=500)

    return JsonResponse({'status': 'error', 'message': 'Method type disallowed.'}, status=405)


def post_likes_view(request, post_id):
    if request.method != 'GET':
        return JsonResponse({'status': 'error', 'message': 'Invalid request method.'}, status=405)

    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)

    post = _get_post_by_id(post_id)
    if not post:
        return JsonResponse({'status': 'error', 'message': 'Post not found.'}, status=404)

    viewer = UserProfile.objects.filter(user_id=user_id).first()
    if not viewer or not _can_access_owner_setting(viewer, post.author, 'who_can_read'):
        return JsonResponse({'status': 'error', 'message': 'You cannot access this post.'}, status=403)
    if not _can_access_owner_setting(viewer, post.author, 'who_can_see_like'):
        return JsonResponse({'status': 'error', 'message': 'Like list is private.'}, status=403)

    liked_by = {}
    for liker in post.likes.all():
        liked_by[liker.user_id] = liker.user_id
    for like in PostLike.objects.filter(post=post):
        liked_by[like.user.user_id] = like.user.user_id
    liked_by = sorted(liked_by.values(), key=str.casefold)
    return JsonResponse({
        'status': 'success',
        'likes_count': len(liked_by),
        'liked_by': liked_by,
    })
      
@csrf_exempt
def delete_post(request):
    if request.method != "POST":
        return JsonResponse({'status': 'error', 'message': 'Invalid request'}, status=405)

    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Please sign in again.'}, status=401)

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'status': 'error', 'message': 'Invalid request body.'}, status=400)

    post_id = data.get('post_id') if isinstance(data, dict) else None
    if not isinstance(post_id, str) or len(post_id) != 24:
        return JsonResponse({'status': 'error', 'message': 'Invalid post ID.'}, status=400)

    try:
        post_object_id = ObjectId(post_id)
        post = UserPost.objects.get(
            id=post_object_id,
            author__user_id=user_id,
        )
    except UserPost.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Post not found.'}, status=404)
    except (InvalidId, TypeError):
        return JsonResponse({'status': 'error', 'message': 'Invalid post ID.'}, status=400)

    post.delete()
    return JsonResponse({'status': 'success', 'message': 'Post deleted successfully.'})

from django.http import JsonResponse
from .models import UserPost, UserProfile, PostComment # Pakka karein ye models hain
import json

from django.http import JsonResponse
from .models import UserPost, UserProfile

def toggle_video_like(request, post_id):
    # 1. Session se user nikalna
    u_id = request.session.get('user_id')
    if not u_id:
        return JsonResponse({'status': 'error', 'message': 'User not logged in'}, status=401)
    
    try:
        # 2. Post aur User fetch karna
        # MongoDB use kar rahe ho isliye ID hamesha string hoti hai
        post = _get_post_by_id(post_id)
        if not post:
            return JsonResponse({'status': 'error', 'message': 'Post not found.'}, status=404)
        user = UserProfile.objects.get(user_id=u_id)
        if not _can_access_owner_setting(user, post.author, 'who_can_read'):
            return JsonResponse({'status': 'error', 'message': 'You cannot view this post.'}, status=403)
        if not _can_access_owner_setting(user, post.author, 'who_can_like'):
            return JsonResponse({'status': 'error', 'message': 'Likes are disabled for this post.'}, status=403)
        
        # 3. Toggle Logic
        if user in post.likes.all():
            post.likes.remove(user)
            liked = False
            print(f"DEBUG: {user.user_id} un-liked post {post_id}")
        else:
            post.likes.add(user)
            liked = True
            print(f"DEBUG: {user.user_id} liked post {post_id}")
            
        post.save() # MongoDB ke liye save() call karna safe rehta hai
        likes_count = _post_like_count(post)
        if liked and user.user_id != post.author.user_id:
            _create_notification(
                user_id=post.author.user_id,
                display_id=user.user_id,
                related_id=str(post.id),
                notification_type='POST_LIKE',
                message='liked your post.',
            )
            if likes_count in CONTENT_MILESTONES:
                _post_milestone_notification(post, likes_count, 'likes')

        return JsonResponse({
            'status': 'success', 
            'liked': liked, 
            'count': (
                likes_count
                if _can_access_owner_setting(user, post.author, 'who_can_see_like')
                else None
            )
        })

    except Exception as e:
        print(f"ERROR in toggle_like: {str(e)}")
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)
  
def add_video_comment(request, post_id):
    if request.method == 'POST':
        u_id = request.session.get('user_id')
        if not u_id:
            return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)
        data = json.loads(request.body)
        text = data.get('comment_text')
        
        post = _get_post_by_id(post_id)
        if not post:
            return JsonResponse({'status': 'error', 'message': 'Post not found.'}, status=404)
        user = UserProfile.objects.get(user_id=u_id)
        if not _can_access_owner_setting(user, post.author, 'who_can_read'):
            return JsonResponse({'status': 'error', 'message': 'You cannot view this post.'}, status=403)
        if not _can_access_owner_setting(user, post.author, 'who_can_comment'):
            return JsonResponse({'status': 'error', 'message': 'Comments are disabled for this post.'}, status=403)
        
        # Database mein store karna
        PostComment.objects.create(
            post=post,
            author=user,
            text=text
        )
        if post.author.user_id != user.user_id:
            _create_notification(
                user_id=post.author.user_id,
                display_id=user.user_id,
                related_id=str(post.id),
                notification_type='POST_COMMENT',
                message=f'commented on your post: "{(text or "")[:100]}"',
            )
        
        # 🔢 Naya count nikalna
        new_count = post.comments.count() 

        return JsonResponse({
            'status': 'success', 
            'user': user.user_id, 
            'text': text,
            'count': new_count  # 👈 Ye count JS ko jayega
        })

def fetch_video_comments(request, post_id):
    post = _get_post_by_id(post_id)
    if not post:
        return JsonResponse(
            {'status': 'error', 'message': 'Post not found.'},
            status=404,
        )

    viewer_id = request.session.get('user_id')
    viewer = UserProfile.objects.filter(user_id=viewer_id).first() if viewer_id else None
    if not _can_access_owner_setting(viewer, post.author, 'who_can_read'):
        return JsonResponse(
            {'status': 'error', 'message': 'You cannot view this post.'},
            status=403,
        )

    comments = post.comments.all().order_by('-created_at')
    comment_data = [
        {'user': comment.author.user_id, 'text': comment.text}
        for comment in comments
    ]
    return JsonResponse({'status': 'success', 'comments': comment_data})

def share_video_count(request, post_id):
    post = UserPost.objects.get(id=post_id)
    post.share_count += 1 # Model mein share_count field honi chahiye
    post.save()
    return JsonResponse({'status': 'success', 'count': post.share_count})

@csrf_exempt
def share_to_user(request, post_id=None):
    if request.method == 'POST':
        try:
            data = json.loads(request.body.decode('utf-8'))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({'status': 'error', 'message': 'Invalid request.'}, status=400)

        u_id = request.session.get('user_id')
        resolved_post_id = post_id or data.get('post_id')
        target_user_id = (data.get('receiver_id') or data.get('target_user') or '').strip()
        if not u_id or not resolved_post_id or not target_user_id:
            return JsonResponse({'status': 'error', 'message': 'Missing required fields!'}, status=400)

        sender = UserProfile.objects.filter(user_id=u_id).first()
        receiver = UserProfile.objects.filter(user_id=target_user_id).first()
        post = _get_post_by_id(resolved_post_id)
        if not sender or not receiver or not post:
            return JsonResponse({'status': 'error', 'message': 'Not found.'}, status=404)

        access_cache = {}
        if not _can_message_user(sender, receiver, cache=access_cache):
            return JsonResponse({'status': 'error', 'message': 'Messaging is unavailable for this recipient.'}, status=403)
        if not _can_access_owner_setting(sender, post.author, 'who_can_share', cache=access_cache):
            return JsonResponse({'status': 'error', 'message': 'Sharing is disabled for this post.'}, status=403)
        if not _can_access_owner_setting(receiver, post.author, 'who_can_read', cache=access_cache):
            return JsonResponse({'status': 'error', 'message': f'@{receiver.user_id} cannot view this private post.'}, status=403)

        PostShare.objects.create(post=post, shared_by=sender, shared_to=receiver)
        Message.objects.create(sender=sender, receiver=receiver, body=f'moon-post:{post.id}')
        share_count = PostShare.objects.filter(post=post).count()
        return JsonResponse({'status': 'success', 'share_count': share_count, 'message': f'Shared with @{target_user_id} 🚀'})
    return JsonResponse({'status': 'error', 'message': 'POST required.'}, status=405)
import json
from django.http import JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from .models import QA_Session, QA_Answer, UserProfile


def qa_post_logic(request):
    u_id = request.session.get('user_id')
    if not u_id:
        return redirect('tm_enters')

    user = get_object_or_404(UserProfile, user_id=u_id)

    if request.method == 'POST':
        question_text = (request.POST.get('question') or '').strip()
        if not question_text:
            return redirect('qa_post_logic')

        has_options = request.POST.get('has_options') == 'on'

        new_qa = QA_Session(
            author=user,
            question=question_text,
            is_poll=has_options,
        )

        if has_options:
            new_qa.opt1 = (request.POST.get('opt1') or '').strip()
            new_qa.opt2 = (request.POST.get('opt2') or '').strip()
            new_qa.opt3 = (request.POST.get('opt3') or '').strip()
            new_qa.opt4 = (request.POST.get('opt4') or '').strip()

        new_qa.save()
        return redirect('qa_feed')

    return render(request, 'core/TM create_qa.html')


def qa_feed(request):
    u_id = request.session.get('user_id')
    if not u_id:
        return redirect('tm_enters')

    me = get_object_or_404(UserProfile, user_id=u_id)
    specific_q_id = request.GET.get('q_id')

    if specific_q_id:
        all_questions = list(
            QA_Session.objects.filter(id=specific_q_id).prefetch_related('answers__author')
        )
    else:
        all_questions = list(
            QA_Session.objects.all().prefetch_related('answers__author').order_by('-created_at')
        )

    for q in all_questions:
        q.user_answered = q.answers.filter(author=me).exists()
        q.is_author = (q.author == me)

    return render(request, 'core/TM QA.html', {
        'all_questions': all_questions,
        'me': me,
    })

def post_answer(request):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Invalid method'}, status=405)

    u_id = request.session.get('user_id')
    if not u_id:
        return JsonResponse({'status': 'error', 'message': 'Login required'}, status=401)

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, TypeError):
        return JsonResponse({'status': 'error', 'message': 'Invalid JSON data'}, status=400)

    q_id = data.get('q_id')
    ans_text = (data.get('ans_text') or '').strip()

    if not q_id or not ans_text:
        return JsonResponse({'status': 'error', 'message': 'Answer cannot be empty.'}, status=400)

    me = UserProfile.objects.filter(user_id=u_id).first()
    if not me:
        return JsonResponse({'status': 'error', 'message': 'User not found'}, status=404)

    q_id_str = str(q_id).strip()
    question = QA_Session.objects.filter(pk=q_id).first()
    if not question:
        question = QA_Session.objects.filter(id=q_id_str).first()
    if not question and q_id_str.isdigit():
        question = QA_Session.objects.filter(pk=int(q_id_str)).first()
    if not question:
        try:
            from bson import ObjectId
            if ObjectId.is_valid(q_id_str):
                question = QA_Session.objects.filter(pk=ObjectId(q_id_str)).first()
        except Exception:
            pass

    if not question:
        return JsonResponse({'status': 'error', 'message': f'Question not found (q_id={q_id})'}, status=404)

    existing_ans = QA_Answer.objects.filter(question=question, author=me).first()
    if existing_ans:
        existing_ans.text = ans_text
        existing_ans.save()
    else:
        QA_Answer.objects.create(
            question=question,
            author=me,
            text=ans_text,
        )

    return JsonResponse({'status': 'success'})
def grade_answer(request):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Invalid method'}, status=405)

    u_id = request.session.get('user_id')
    if not u_id:
        return JsonResponse({'status': 'error', 'message': 'Login required'}, status=401)

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, TypeError):
        return JsonResponse({'status': 'error', 'message': 'Invalid JSON data'}, status=400)

    ans_id = data.get('ans_id')
    is_correct = data.get('is_correct')

    if ans_id is None or not isinstance(is_correct, bool):
        return JsonResponse({'status': 'error', 'message': 'Invalid grading payload'}, status=400)

    ans_id_str = str(ans_id).strip()
    ans = QA_Answer.objects.select_related('question__author').filter(pk=ans_id).first()
    if not ans:
        ans = QA_Answer.objects.select_related('question__author').filter(id=ans_id_str).first()
    if not ans and ans_id_str.isdigit():
        ans = QA_Answer.objects.select_related('question__author').filter(pk=int(ans_id_str)).first()
    if not ans:
        try:
            from bson import ObjectId
            if ObjectId.is_valid(ans_id_str):
                ans = QA_Answer.objects.select_related('question__author').filter(pk=ObjectId(ans_id_str)).first()
        except Exception:
            pass

    if not ans:
        return JsonResponse({'status': 'error', 'message': 'Answer not found'}, status=404)

    if ans.question.author.user_id != u_id:
        return JsonResponse({'status': 'error', 'message': 'Only the question author can grade this answer.'}, status=403)

    ans.is_correct = is_correct
    ans.save()

    return JsonResponse({'status': 'success', 'is_correct': ans.is_correct})

@require_POST
def place_order(request):
    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Login required to place an order.'}, status=401)

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'status': 'error', 'message': 'Invalid order request.'}, status=400)

    product_id = data.get('product_id')
    if not product_id:
        return JsonResponse({'status': 'error', 'message': 'Select a product before ordering.'}, status=400)
    try:
        product_object_id = ObjectId(str(product_id))
    except (InvalidId, TypeError, ValueError):
        return JsonResponse({'status': 'error', 'message': 'Selected product was not found.'}, status=404)

    product = Product.objects.filter(pk=product_object_id).first()
    if not product:
        return JsonResponse({'status': 'error', 'message': 'This product is no longer available.'}, status=404)

    buyer = UserProfile.objects.filter(user_id=user_id).first()
    if not buyer:
        return JsonResponse({'status': 'error', 'message': 'Account not found. Please sign in again.'}, status=401)
    if product.seller_id == buyer.pk:
        return JsonResponse({'status': 'error', 'message': 'You cannot order your own product.'}, status=400)

    required_fields = {
        'receiver_name': 'Receiver name',
        'receiver_phone': 'Receiver phone',
        'delivery_address': 'Delivery address',
        'city': 'City',
        'state': 'State',
        'postal_code': 'Postal code',
    }
    cleaned = {
        field: str(data.get(field, '')).strip()
        for field in required_fields
    }
    for field, label in required_fields.items():
        if not cleaned[field]:
            return JsonResponse({'status': 'error', 'message': f'{label} is required.'}, status=400)
    if len(cleaned['receiver_name']) > 100 or len(cleaned['city']) > 100 or len(cleaned['state']) > 100:
        return JsonResponse({'status': 'error', 'message': 'Name, city, and state must be 100 characters or fewer.'}, status=400)
    if len(cleaned['delivery_address']) > 1000:
        return JsonResponse({'status': 'error', 'message': 'Delivery address must be 1,000 characters or fewer.'}, status=400)
    if not re.fullmatch(r'[0-9+() -]{7,20}', cleaned['receiver_phone']) or not 7 <= sum(
        character.isdigit() for character in cleaned['receiver_phone']
    ) <= 15:
        return JsonResponse({'status': 'error', 'message': 'Enter a valid receiver phone number.'}, status=400)
    if not re.fullmatch(r'[A-Za-z0-9 -]{4,12}', cleaned['postal_code']):
        return JsonResponse({'status': 'error', 'message': 'Enter a valid postal code.'}, status=400)

    optional_fields = (
        'landmark',
        'alternate_receiver_name',
        'alternate_receiver_phone',
        'alternate_receiver_relationship',
        'delivery_instructions',
    )
    optional = {
        field: str(data.get(field, '')).strip()
        for field in optional_fields
    }
    field_limits = {
        'landmark': 200,
        'alternate_receiver_name': 100,
        'alternate_receiver_phone': 20,
        'alternate_receiver_relationship': 60,
        'delivery_instructions': 1000,
    }
    if any(len(optional[field]) > limit for field, limit in field_limits.items()):
        return JsonResponse({'status': 'error', 'message': 'One or more optional delivery details are too long.'}, status=400)
    if optional['alternate_receiver_name'] and not optional['alternate_receiver_phone']:
        return JsonResponse({
            'status': 'error',
            'message': 'Add the alternate receiver phone number so delivery can be verified.',
        }, status=400)
    if optional['alternate_receiver_phone'] and (
        not re.fullmatch(r'[0-9+() -]{7,20}', optional['alternate_receiver_phone'])
        or not 7 <= sum(character.isdigit() for character in optional['alternate_receiver_phone']) <= 15
    ):
        return JsonResponse({'status': 'error', 'message': 'Enter a valid alternate receiver phone number.'}, status=400)

    order = MarketOrder.objects.create(
        buyer=buyer,
        product=product,
        **cleaned,
        **optional,
    )
    MarketOrderUpdate.objects.create(
        order=order,
        updated_by=buyer,
        update_type='tracking',
        status=order.status,
        message='Order placed',
    )
    return JsonResponse({'status': 'success', 'order_id': str(order.id)})
from .models import MarketOrder


@require_POST
def market_order_action(request, order_id):
    user_id = request.session.get('user_id')
    if not user_id:
        return redirect('tm_enters')

    try:
        order_object_id = ObjectId(str(order_id))
    except (InvalidId, TypeError, ValueError):
        raise Http404('Order not found.')
    order = get_object_or_404(
        MarketOrder.objects.select_related('buyer', 'product', 'product__seller'),
        pk=order_object_id,
    )
    user = UserProfile.objects.filter(user_id=user_id).first()
    if not user:
        return redirect('tm_enters')

    action = request.POST.get('action', '').strip()
    if action == 'tracking':
        if order.product.seller_id != user.pk:
            raise Http404('Order not found.')
        allowed_statuses = {
            'Confirmed',
            'Packed',
            'Shipped',
            'Out for delivery',
            'Delivered',
            'Cancelled',
            'Delivery issue',
        }
        status = request.POST.get('status', '').strip()
        location = request.POST.get('location', '').strip()
        expected_value = request.POST.get('expected_delivery', '').strip()
        message = request.POST.get('message', '').strip()
        if status not in allowed_statuses:
            messages.error(request, 'Choose a valid order status.')
        elif len(location) > 200 or len(message) > 1000:
            messages.error(request, 'Location or update note is too long.')
        else:
            expected_delivery = None
            try:
                if expected_value:
                    expected_delivery = date.fromisoformat(expected_value)
                    if expected_delivery < timezone.localdate():
                        raise ValueError
            except ValueError:
                messages.error(request, 'Choose a valid expected delivery date.')
            else:
                order.status = status
                order.save(update_fields=['status'])
                MarketOrderUpdate.objects.create(
                    order=order,
                    updated_by=user,
                    update_type='tracking',
                    status=status,
                    location=location,
                    expected_delivery=expected_delivery,
                    message=message,
                )
                messages.success(request, 'Order tracking has been updated.')
        return redirect('go_to_market' if request.POST.get('source') == 'my_market' else 'order_history')

    if order.buyer_id != user.pk:
        raise Http404('Order not found.')

    if action == 'complaint':
        category = request.POST.get('category', '').strip()
        message = request.POST.get('message', '').strip()
        if category not in {'Order not received', 'Damaged or missing item', 'Other'}:
            messages.error(request, 'Choose a valid order issue.')
        elif not message or len(message) > 1000:
            messages.error(request, 'Describe the issue in 1,000 characters or fewer.')
        else:
            MarketOrderUpdate.objects.create(
                order=order,
                updated_by=user,
                update_type='complaint',
                category=category,
                message=message,
            )
            messages.success(request, 'Your order complaint has been saved.')
    elif action == 'feedback':
        try:
            rating = int(request.POST.get('rating', ''))
        except (TypeError, ValueError):
            rating = 0
        message = request.POST.get('message', '').strip()
        if rating not in range(1, 6) or len(message) > 1000:
            messages.error(request, 'Choose a rating from 1 to 5 and keep feedback under 1,000 characters.')
        else:
            MarketOrderUpdate.objects.create(
                order=order,
                updated_by=user,
                update_type='feedback',
                rating=rating,
                message=message,
            )
            messages.success(request, 'Your order experience feedback has been saved.')
    else:
        messages.error(request, 'Choose a valid order action.')
    return redirect('order_history')


def my_orders_view(request):
    u_id = request.session.get('user_id')
    if not u_id: return redirect('tm_enters')
    me = UserProfile.objects.get(user_id=u_id)
    
    # Is user ke saare orders fetch karo
    orders = MarketOrder.objects.filter(buyer=me).select_related(
        'product', 'product__seller',
    ).prefetch_related('updates').order_by('-ordered_at')
    incoming_orders = MarketOrder.objects.filter(
        product__seller=me,
    ).exclude(buyer=me).select_related(
        'product', 'buyer',
    ).prefetch_related('updates').order_by('-ordered_at')
    
    return render(request, 'core/TM storing your order.html', {
        'orders': orders,
        'incoming_orders': incoming_orders,
    })

from django.shortcuts import render, redirect
from django.http import JsonResponse
from django.core.mail import send_mail
from .models import UserProfile, QA_Answer

# 🪐 1. Rewards Dashboard View
def reward_view(request):
    u_id = request.session.get('user_id')
    if not u_id:
        return redirect('tm_enters')
        
    user = UserProfile.objects.get(user_id=u_id)
    
    try:
        # User ke sahi answers ka raw count nikalenge (e.g., 4200)
        correct_answers_count = QA_Answer.objects.filter(author=user, is_correct=True).count()
    except Exception:
        all_user_answers = QA_Answer.objects.filter(author=user)
        correct_answers_count = sum(1 for ans in all_user_answers if getattr(ans, 'is_correct', False) == True)
    
    # Max cap 5000 tak secure kiya
    if correct_answers_count > 5000:
        correct_answers_count = 5000
        
    user.stars = correct_answers_count
    user.save()
    
    # 5000 pure hote hi 10 rewards active honge
    rewards_count = 10 if correct_answers_count >= 5000 else 0
    
    return render(request, 'core/TM_rewards.html', {
        'user': user,
        'correct_count': correct_answers_count, # 🚨 Raw count (e.g. 5000)
        'rewards_count': rewards_count
    })

# 🪐 2. Email Claim System API
def claim_reward_api(request):
    if request.method == 'POST':
        u_id = request.session.get('user_id')
        if not u_id:
            return JsonResponse({'status': 'error', 'message': 'Session Expired'}, status=401)
            
        user = UserProfile.objects.get(user_id=u_id)
        
        if user.stars < 5000:
            return JsonResponse({'status': 'error', 'message': 'Minimum 5000 stars required!'}, status=400)
            
        # 📨 Mail Structure to Admin
        subject = f"🚀 Ⲙ∞Ꮑ Reward Claim Request from @{user.user_id}"
        message = f"Hello Admin,\n\nUser @{user.user_id} has reached 5000 Stars and claimed their 10 Reward units.\n\nPlease scan their profile and send the reward to their registered ecosystem channel."
        from_email = 'your-moon-app@gmail.com' # Aapka system mail
        admin_email = ['admin-goldsmith@gmail.com'] # Jahan aapko mail chahiye
        
        try:
            send_mail(subject, message, from_email, admin_email, fail_silently=False)
            return JsonResponse({'status': 'success', 'message': 'Claim request sent successfully!'})
        except Exception as e:
            return JsonResponse({'status': 'error', 'message': f'Mail delivery failed: {str(e)}'}, status=500)
        
from django.shortcuts import render
from django.http import JsonResponse
from django.views.decorators.http import require_POST
from django.views.decorators.csrf import csrf_exempt
from .models import UserProfile, UserPost

# 1. Reel Page dikhane ke liye
def healthz_view(request):
    return JsonResponse({'status': 'ok'})


def make_reel_view(request):
    return render(request, 'core/TM reel maker.html') # Tumhari file ka path

# 2. Reel Upload karne ke liye
@csrf_exempt
@require_POST
def post_reel_view(request):
    video_file = request.FILES.get('video')
    u_id = request.session.get('user_id')
    if not u_id:
        return JsonResponse({'status': 'error', 'message': 'Login required to post a reel.'}, status=401)
    if not video_file:
        return JsonResponse({'status': 'error', 'message': 'Record or select a video first.'}, status=400)
    video_extensions = {'.mp4', '.mov', '.avi', '.mkv', '.webm', '.m4v'}
    file_extension = os.path.splitext(video_file.name)[1].lower()
    if not (video_file.content_type or '').startswith('video/') and file_extension not in video_extensions:
        return JsonResponse({'status': 'error', 'message': 'The uploaded file is not a video.'}, status=400)

    user = UserProfile.objects.filter(user_id=u_id).first()
    if not user:
        return JsonResponse({'status': 'error', 'message': 'Account not found. Please sign in again.'}, status=401)

    reel = UserPost.objects.create(
        author=user,
        post_image=video_file,
        media_type='video',
        is_reel=True,
    )
    response = JsonResponse({
        'status': 'success',
        'reel_id': str(reel.id),
        'watch_url': '/watch_show/',
    })
    response['Cache-Control'] = 'private, no-store'
    return response

import os
from django.conf import settings
from django.http import JsonResponse

def get_stickers(request):
    category = request.GET.get('cat', 'emoji')
    # Path: project_root/static/stickers/category/
    sticker_path = os.path.join(settings.BASE_DIR, 'static', 'stickers', category)
    
    # Path verification
    if not os.path.exists(sticker_path):
        return JsonResponse({'status': 'error', 'message': f'Folder {category} not found at {sticker_path}'})
    
    # list each file
    files = [f for f in os.listdir(sticker_path) if f.lower().endswith(('.png', '.jpg', '.jpeg', '.gif','.webp'))]
    return JsonResponse({'stickers': files})


def get_sticker_frames(request):
    if request.method == 'POST':
        sticker = request.FILES.get('sticker_file')
        if (
            not sticker
            or not sticker.name.lower().endswith(('.gif', '.webp'))
            or sticker.size > 8 * 1024 * 1024
        ):
            return JsonResponse({'status': 'error', 'message': 'Invalid or oversized sticker'}, status=400)
        sticker_source = sticker
    elif request.method == 'GET':
        category = request.GET.get('cat', '')
        filename = request.GET.get('name', '')
        if category not in {'emoji', 'gif', 'seens'} or not filename:
            return JsonResponse({'status': 'error', 'message': 'Invalid sticker'}, status=400)

        sticker_directory = os.path.realpath(
            os.path.join(settings.BASE_DIR, 'static', 'stickers', category),
        )
        sticker_path = os.path.realpath(os.path.join(sticker_directory, filename))
        if (
            os.path.basename(filename) != filename
            or os.path.commonpath([sticker_directory, sticker_path]) != sticker_directory
            or not os.path.isfile(sticker_path)
            or not filename.lower().endswith(('.gif', '.webp'))
        ):
            return JsonResponse({'status': 'error', 'message': 'Sticker not found'}, status=404)
        if os.path.getsize(sticker_path) > 8 * 1024 * 1024:
            return JsonResponse({'status': 'error', 'message': 'Sticker is too large'}, status=413)
        sticker_source = sticker_path
    else:
        return JsonResponse({'status': 'error', 'message': 'GET or POST required'}, status=405)

    from base64 import b64encode
    from io import BytesIO
    from PIL import Image

    try:
        with Image.open(sticker_source) as sticker:
            frame_count = getattr(sticker, 'n_frames', 1)
            if frame_count < 2:
                return JsonResponse(
                    {'status': 'error', 'message': 'Sticker has no animation frames'},
                    status=400,
                )
            if sticker.width * sticker.height > 20_000_000 or frame_count > 300:
                return JsonResponse(
                    {'status': 'error', 'message': 'Sticker animation is too large'},
                    status=413,
                )

            frame_limit = 30
            frames = []
            for frame_number in range(min(frame_count, frame_limit)):
                start = frame_number * frame_count // frame_limit if frame_count > frame_limit else frame_number
                end = (frame_number + 1) * frame_count // frame_limit if frame_count > frame_limit else frame_number + 1
                duration = 0
                for source_frame in range(start, end):
                    sticker.seek(source_frame)
                    duration += sticker.info.get('duration', 100)

                sticker.seek(start)
                frame = sticker.convert('RGBA')
                frame.thumbnail((160, 160), Image.Resampling.LANCZOS)
                encoded_frame = BytesIO()
                frame.save(encoded_frame, format='PNG', optimize=True)
                frames.append({
                    'image': 'data:image/png;base64,' + b64encode(encoded_frame.getvalue()).decode('ascii'),
                    'duration': max(20, duration),
                })
    except (OSError, ValueError) as error:
        return JsonResponse(
            {'status': 'error', 'message': f'Could not decode sticker animation: {error}'},
            status=400,
        )

    response = JsonResponse({'frames': frames})
    response['Cache-Control'] = 'public, max-age=3600'
    return response


def get_music(request):
    music_path = os.path.join(settings.BASE_DIR, 'static', 'music')
    files = [f for f in os.listdir(music_path) if f.endswith(('.mp3', '.mpeg'))]
    return JsonResponse({'music_files': files})

from django.http import JsonResponse
from .models import UserProfile

def get_moon_users(request):
    # Logged-in user ki ID lo
    current_u_id = request.session.get('user_id')
    search_query = request.GET.get('search', '').strip()
    
    # Filter users by typed query if provided
    all_users = UserProfile.objects.exclude(user_id=current_u_id)
    if search_query:
        all_users = all_users.filter(user_id__icontains=search_query)[:20]
    else:
        all_users = all_users[:25]
    
    users_list = []
    for u in all_users:
        users_list.append({
            'id': u.user_id,
            'username': u.user_id, # Tumhara user_id hi username hai
            'is_hidden': False # Yahan tum database se check kar sakti ho ki kya wo pehle se hidden hai
        })
        
    return JsonResponse({'users': users_list})

import json

def toggle_hide_user(request):
    if request.method == 'POST':
        data = json.loads(request.body)
        target_user_id = data.get('user_id')
        # Yahan apni HiddenUsers table mein record add/remove karo
        # Story.objects.get(...) ya custom Privacy model
        return JsonResponse({'status': 'success'})
    
import json
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from .models import UserProfile, Group, GroupMessage # Ensure tumhara Group model imported hai

def _group_admin_ids(group):
    admin_ids = group.admin_ids or [group.created_by.user_id]
    if isinstance(admin_ids, str):
        try:
            admin_ids = json.loads(admin_ids)
        except (TypeError, ValueError):
            admin_ids = [admin_ids]
    return [str(admin_id) for admin_id in admin_ids]

@csrf_exempt
def create_group(request):
    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            group_name = data.get('name')
            user_ids = data.get('users', [])
            
            # Group create karo
            creator = UserProfile.objects.get(user_id=request.session.get('user_id'))
            new_group = Group.objects.create(name=group_name, created_by=creator)
            new_group.admin_ids = [creator.user_id]
            new_group.save()
            
            # Members add karo
            members = UserProfile.objects.filter(user_id__in=user_ids)
            new_group.members.set(members)
            new_group.members.add(creator) # Creator ko bhi add kiya
            
            return JsonResponse({'status': 'success', 'group_id': str(new_group.pk)})
        except Exception as e:
            return JsonResponse({'status': 'error', 'message': str(e)}, status=500)
    return JsonResponse({'status': 'error'}, status=400)
# Group Chat Open karne ka View (Ise views.py mein add karo)
def group_chat_view(request, group_id):
    try:
        u_id = request.session.get('user_id')
        if not u_id:
            return redirect('tm_enters')
        group = Group.objects.get(pk=ObjectId(str(group_id)))
        current_user = UserProfile.objects.get(user_id=u_id)
        if not group.members.filter(user_id=u_id).exists():
            return redirect('chat_mate')

        blocked_ids = (group.member_blocks or {}).get(current_user.user_id, [])
        members = list(group.members.all())
        member_ids = {member.user_id for member in members}
        available_users = [user for user in UserProfile.objects.all() if user.user_id not in member_ids][:150]
        messages = [
            message for message in GroupMessage.objects.filter(group=group).select_related('sender').order_by('timestamp')
            if message.is_system or message.sender.user_id not in blocked_ids
        ]
        _attach_shared_item_cards(messages, current_user, include_stories=False)
        read_state = GroupReadState.objects.filter(group=group, user=current_user).first()
        if read_state:
            read_state.last_read_at = timezone.now()
            read_state.save()
        else:
            GroupReadState.objects.create(
                group=group,
                user=current_user,
                last_read_at=timezone.now(),
            )
        admin_ids = _group_admin_ids(group)
        is_admin = current_user.user_id in admin_ids

        response = render(request, 'core/group_chat.html', {
            'group': group,
            'messages': messages,
            'current_user': current_user,
            'is_admin': is_admin,
            'admin_ids': admin_ids,
            'members': members,
            'available_users': available_users,
            'blocked_ids': blocked_ids,
        })
        response['Cache-Control'] = 'private, no-store'
        return response
    except (Group.DoesNotExist, ValueError):
        return redirect('chat_mate')
   
import json
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from .models import GroupMessage, Group, UserProfile

@csrf_exempt
def send_group_msg(request, group_id):
    if request.method == 'POST':
        u_id = request.session.get('user_id')
        if not u_id:
            return JsonResponse({'status': 'error', 'message': 'Unauthorized'}, status=401)

        try:
            sender = UserProfile.objects.get(user_id=u_id)
            group = Group.objects.get(pk=ObjectId(str(group_id)))
            if not group.members.filter(user_id=u_id).exists():
                return JsonResponse({'status': 'error', 'message': 'You are not a group member.'}, status=403)
            
            # Check karte hain ki request JSON hai ya FormData (Image/File wali)
            if request.content_type and 'application/json' in request.content_type:
                data = json.loads(request.body)
                body = data.get('body', '')
                image = None
            else:
                body = request.POST.get('body', '')
                image = request.FILES.get('media') # ya request.FILES.get('image')

            # Database me save karo
            GroupMessage.objects.create(
                group=group,
                sender=sender,
                body=body,
                image=image
            )
            return JsonResponse({'status': 'success'})
        except Exception as e:
            return JsonResponse({'status': 'error', 'message': str(e)}, status=400)
            
    return JsonResponse({'status': 'error', 'message': 'Invalid request'}, status=400)


@csrf_exempt
def group_manage(request, group_id):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'POST required.'}, status=405)

    u_id = request.session.get('user_id')
    if not u_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)

    try:
        group = Group.objects.get(pk=ObjectId(str(group_id)))
        current_user = UserProfile.objects.get(user_id=u_id)
        if not group.members.filter(user_id=u_id).exists():
            return JsonResponse({'status': 'error', 'message': 'You are not a group member.'}, status=403)

        data = json.loads(request.body or '{}') if request.content_type and 'application/json' in request.content_type else request.POST
        action = data.get('action')
        admin_ids = _group_admin_ids(group)
        is_admin = current_user.user_id in admin_ids

        if action == 'toggle_block':
            target_id = str(data.get('user_id', ''))
            if target_id == current_user.user_id or not group.members.filter(user_id=target_id).exists():
                return JsonResponse({'status': 'error', 'message': 'Choose another current group member.'}, status=400)
            member_blocks = dict(group.member_blocks or {})
            blocked = list(member_blocks.get(current_user.user_id, []))
            if target_id in blocked:
                blocked.remove(target_id)
                is_blocked = False
            else:
                blocked.append(target_id)
                is_blocked = True
            member_blocks[current_user.user_id] = blocked
            group.member_blocks = member_blocks
            group.save()
            return JsonResponse({'status': 'success', 'blocked': is_blocked})

        if action == 'leave':
            reason = str(data.get('reason', '')).strip()
            if reason == 'Other':
                reason = str(data.get('other_reason', '')).strip()
            if not reason:
                return JsonResponse({'status': 'error', 'message': 'Select or enter a reason.'}, status=400)

            remaining_members = list(group.members.exclude(pk=current_user.pk))
            if current_user.user_id in admin_ids and remaining_members and len(admin_ids) == 1:
                return JsonResponse({'status': 'error', 'message': 'Promote another member to admin before leaving.'}, status=400)

            GroupMessage.objects.create(
                group=group,
                sender=current_user,
                body=f"{current_user.user_id} left the group. Reason: {reason}",
                is_system=True,
            )
            group.members.remove(current_user)
            group.member_blocks = {key: value for key, value in (group.member_blocks or {}).items() if key != current_user.user_id}
            group.admin_ids = [admin_id for admin_id in admin_ids if admin_id != current_user.user_id]
            group.save()
            if not remaining_members:
                group.delete()
            return JsonResponse({'status': 'success', 'redirect_url': '/chat_mate/'})

        if action == 'request_admin':
            if is_admin:
                return JsonResponse({'status': 'error', 'message': 'You are already a group admin.'}, status=400)
            target_admin_id = str(data.get('target_admin_id', ''))
            request_text = str(data.get('request_text', '')).strip()
            if target_admin_id not in admin_ids or not group.members.filter(user_id=target_admin_id).exists():
                return JsonResponse({'status': 'error', 'message': 'Choose a current group admin.'}, status=400)
            if not request_text:
                return JsonResponse({'status': 'error', 'message': 'Write a short message for the admin.'}, status=400)
            GroupMessage.objects.create(
                group=group,
                sender=current_user,
                body=f"Admin request: @{current_user.user_id} asked @{target_admin_id} to make them an admin. Message: {request_text}",
                is_system=True,
            )
            return JsonResponse({'status': 'success'})

        if not is_admin:
            return JsonResponse({'status': 'error', 'message': 'Only group admins can do that.'}, status=403)

        if action == 'add_member':
            target = UserProfile.objects.get(user_id=data.get('user_id'))
            if not _can_access_owner_setting(
                current_user,
                target,
                'who_can_add_group',
            ):
                return JsonResponse(
                    {
                        'status': 'error',
                        'message': 'This user does not allow group invitations from you.',
                    },
                    status=403,
                )
            group.members.add(target)
            GroupMessage.objects.create(group=group, sender=current_user, body=f"{target.user_id} was added to the group.", is_system=True)
            return JsonResponse({'status': 'success'})

        if action == 'remove_member':
            target = UserProfile.objects.get(user_id=data.get('user_id'))
            if target.user_id == current_user.user_id:
                return JsonResponse({'status': 'error', 'message': 'Use Leave group to remove yourself.'}, status=400)
            if not group.members.filter(user_id=target.user_id).exists():
                return JsonResponse({'status': 'error', 'message': 'Member not found.'}, status=404)
            GroupMessage.objects.create(group=group, sender=current_user, body=f"{target.user_id} was removed from the group.", is_system=True)
            group.members.remove(target)
            if target.user_id in admin_ids:
                group.admin_ids = [admin_id for admin_id in admin_ids if admin_id != target.user_id]
                group.save()
            return JsonResponse({'status': 'success'})

        if action == 'promote_admin':
            target = UserProfile.objects.get(user_id=data.get('user_id'))
            if not group.members.filter(user_id=target.user_id).exists():
                return JsonResponse({'status': 'error', 'message': 'Member not found.'}, status=404)
            if target.user_id not in admin_ids:
                admin_ids.append(target.user_id)
                group.admin_ids = admin_ids
                group.save()
                GroupMessage.objects.create(group=group, sender=current_user, body=f"{target.user_id} is now a group admin.", is_system=True)
            return JsonResponse({'status': 'success'})

        if action == 'update_settings':
            group.name = request.POST.get('name', group.name).strip() or group.name
            if request.FILES.get('wallpaper'):
                group.wallpaper = request.FILES['wallpaper']
            if request.FILES.get('dp'):
                group.dp = request.FILES['dp']
            group.save()
            return JsonResponse({'status': 'success'})

        return JsonResponse({'status': 'error', 'message': 'Unknown group action.'}, status=400)
    except (Group.DoesNotExist, UserProfile.DoesNotExist):
        return JsonResponse({'status': 'error', 'message': 'Group or user was not found.'}, status=404)
    except (ValueError, json.JSONDecodeError):
        return JsonResponse({'status': 'error', 'message': 'Invalid request data.'}, status=400)
import os
from django.conf import settings
from django.http import JsonResponse
import os
from django.conf import settings
from django.http import JsonResponse

def get_media_assets(request):
    media_type = request.GET.get('type', 'emoji') # emoji, seens, ya gif
    
    # Direct project ke andar static folder ka path define karo
    target_dir = os.path.join(settings.BASE_DIR, 'static', 'stickers', media_type)
    
    assets = []
    if os.path.exists(target_dir):
        # Folder ki saari images utha lo
        assets = sorted([f for f in os.listdir(target_dir) if f.lower().endswith(('.webp', '.png', '.gif', '.jpg', '.jpeg'))])
    
    return JsonResponse({'assets': assets})

import json
from django.http import JsonResponse
from django.db.models import Q
from django.views.decorators.csrf import csrf_exempt
from .models import OpenMessage, UserProfile

def open_chat_view(request):
    # Chat mates ki list fetch karo taaki custom selection mein dikha sako
    chat_mates = UserProfile.objects.exclude(user_id=request.session.get('user_id'))
    return render(request, 'core/TM open_chat.html', {'chat_mates': chat_mates, 'my_id': request.session.get('user_id')})

@csrf_exempt
def send_open_msg(request):
    """Message save karne ka view"""
    if request.method == 'POST':
        data = json.loads(request.body)
        me = UserProfile.objects.get(user_id=request.session.get('user_id'))
        
        # Message save karo
        msg = OpenMessage.objects.create(
            sender=me,
            body=data.get('body'),
            visibility=data.get('visibility')
        )
        
        # Agar custom selection hai, toh allowed_users add karo
        if data.get('visibility') == 'custom':
            allowed = UserProfile.objects.filter(user_id__in=data.get('allowed_users', []))
            msg.allowed_users.set(allowed)
            
        return JsonResponse({'status': 'sent'})
    return JsonResponse({'status': 'error'}, status=400)

def get_open_msgs(request):
    """Visibility filter ke saath messages fetch karne ka view"""
    me = UserProfile.objects.get(user_id=request.session.get('user_id'))
    
    # Filtering Logic:
    # 1. Everyone message
    # 2. Tracking (Jise main follow karta hoon)
    # 3. Trackers (Jo mujhe follow karte hain)
    # 4. Custom (Jisme main allowed hoon)
    msgs = OpenMessage.objects.filter(
        Q(visibility='everyone') |
        Q(visibility='tracking', sender__in=me.following.all()) | 
        Q(visibility='trackers', sender__in=me.followers.all()) |
        Q(visibility='custom', allowed_users=me)
    ).distinct().order_by('-timestamp')
    
    # Frontend ke liye data format
    data = [
        {'sender': m.sender.user_id, 'body': m.body} 
        for m in msgs
    ]
    return JsonResponse(data, safe=False)

from .models import Group # GroupChat ki jagah Group import karo

def group_chat_settings(request, group_id):
    group = get_object_or_404(Group, pk=ObjectId(str(group_id)))
    u_id = request.session.get('user_id')
    if not u_id or not group.members.filter(user_id=u_id).exists():
        return redirect('chat_mate')
    admin_ids = _group_admin_ids(group)
    if u_id not in admin_ids:
        return redirect('group_chat', group_id=str(group.pk))
    if request.method == 'POST':
        group.name = request.POST.get('name', group.name)
        if request.FILES.get('dp'):
            group.dp = request.FILES['dp']
        if request.FILES.get('wallpaper'):
            group.wallpaper = request.FILES['wallpaper']
        group.save()
        return JsonResponse({'status': 'updated'})
    members = list(group.members.all())
    blocked_ids = (group.member_blocks or {}).get(u_id, [])
    return render(request, 'core/gp_chat_setting.html', {
        'group': group,
        'members': members,
        'admin_ids': admin_ids,
        'blocked_ids': blocked_ids,
        'current_user_id': u_id,
    })

def _message_action_user(request):
    user_id = request.session.get('user_id')
    if not user_id:
        return None, JsonResponse(
            {'status': 'error', 'message': 'Login required.'},
            status=401,
        )
    user = UserProfile.objects.filter(user_id=user_id).first()
    if not user:
        return None, JsonResponse(
            {'status': 'error', 'message': 'User not found.'},
            status=401,
        )
    return user, None


def _get_message_for_action(request, require_sender=False):
    user, error = _message_action_user(request)
    if error:
        return user, None, error

    raw_message_id = request.POST.get('msg_id', '')
    try:
        message_id = ObjectId(raw_message_id)
    except (InvalidId, TypeError):
        return user, None, JsonResponse(
            {'status': 'error', 'message': 'Invalid message ID.'},
            status=400,
        )
    try:
        message = Message.objects.get(id=message_id)
    except Message.DoesNotExist:
        return user, None, JsonResponse(
            {'status': 'error', 'message': 'Message not found.'},
            status=404,
        )

    receiver_id = request.POST.get('receiver_id')
    if not receiver_id:
        return user, None, JsonResponse(
            {'status': 'error', 'message': 'Chat recipient is required.'},
            status=400,
        )
    if receiver_id == user.user_id or {
        message.sender.user_id,
        message.receiver.user_id,
    } != {user.user_id, receiver_id}:
        return user, None, JsonResponse(
            {'status': 'error', 'message': 'Message does not belong to this chat.'},
            status=404,
        )
    if require_sender and message.sender.user_id != user.user_id:
        return user, None, JsonResponse(
            {'status': 'error', 'message': 'You can only manage your own messages.'},
            status=403,
        )
    if not require_sender and user.user_id not in {
        message.sender.user_id,
        message.receiver.user_id,
    }:
        return user, None, JsonResponse(
            {'status': 'error', 'message': 'Message not found.'},
            status=404,
        )
    return user, message, None


def unsent_message_view(request):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'POST required.'}, status=405)
    user, message, error = _get_message_for_action(request, require_sender=True)
    if error:
        return error
    message.delete()
    return JsonResponse({'status': 'success'})


def edit_personal_chat_message(request):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'POST required.'}, status=405)
    user, message, error = _get_message_for_action(request, require_sender=True)
    if error:
        return error
    if not _is_plain_text_chat_message(message):
        return JsonResponse(
            {'status': 'error', 'message': 'Only plain text messages can be edited.'},
            status=400,
        )
    body = request.POST.get('message', '').strip()
    if not body:
        return JsonResponse({'status': 'error', 'message': 'Message cannot be empty.'}, status=400)
    if len(body) > 10000:
        return JsonResponse({'status': 'error', 'message': 'Message is too long.'}, status=400)
    message.body = body
    message.save()
    return JsonResponse({'status': 'success', 'message': body})


def duplicate_personal_chat_message(request):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'POST required.'}, status=405)
    user, message, error = _get_message_for_action(request)
    if error:
        return error

    action = request.POST.get('action')
    chat_partner = (
        message.receiver
        if message.sender.user_id == user.user_id
        else message.sender
    )
    chat_partner_id = chat_partner.user_id
    target_user_id = request.POST.get('target_user_id', '')
    if action not in {'resend', 'forward'} or not target_user_id:
        return JsonResponse({'status': 'error', 'message': 'Invalid send request.'}, status=400)
    if action == 'resend' and target_user_id != chat_partner_id:
        return JsonResponse(
            {'status': 'error', 'message': 'Resend must use the original chat.'},
            status=400,
        )
    if action == 'forward' and target_user_id == chat_partner_id:
        return JsonResponse(
            {'status': 'error', 'message': 'Use resend for the original chat.'},
            status=400,
        )

    target = UserProfile.objects.filter(user_id=target_user_id).first()
    if not target or not _can_message_user(user, target):
        return JsonResponse(
            {'status': 'error', 'message': 'You cannot send messages to this user.'},
            status=403,
        )

    message_data = {
        'sender': user,
        'receiver': target,
        'body': message.body or '',
    }
    for field_name in ('post_media', 'audio_file', 'video_note', 'voice_note'):
        file_name = getattr(message, field_name).name
        if file_name:
            message_data[field_name] = file_name
    duplicate = Message.objects.create(**message_data)
    return JsonResponse({'status': 'success', 'message_id': str(duplicate.id)})


def toggle_save_chat_message(request):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'POST required.'}, status=405)
    user, message, error = _get_message_for_action(request)
    if error:
        return error

    saved_message = SavedChatMessage.objects.filter(user=user, message=message).first()
    if saved_message:
        saved_message.delete()
        is_saved = False
    else:
        SavedChatMessage.objects.create(user=user, message=message)
        is_saved = True
    return JsonResponse({'status': 'success', 'is_saved': is_saved})


def toggle_pin_message_view(request):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'POST required.'}, status=405)
    user, message, error = _get_message_for_action(request)
    if error:
        return error
    message.is_pinned = not message.is_pinned
    message.save()
    return JsonResponse({'status': 'success', 'is_pinned': message.is_pinned})

def change_account_satus(request):
    user_id = request.session.get('user_id')
    if not user_id:
        return redirect('tm_enters')
    user = UserProfile.objects.filter(user_id=user_id).first()
    if not user:
        return redirect('tm_enters')
    return render(request, 'core/TM change.html', {'user': user})

import json
from django.http import JsonResponse

@csrf_exempt
def toggle_save_post(request):
    if request.method == 'POST':
        try:
            data = json.loads(request.body.decode('utf-8'))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({'status': 'error', 'message': 'Invalid request.'}, status=400)
        post_id = data.get('post_id')
        user_id = request.session.get('user_id')

        if not user_id:
            return JsonResponse({'status': 'error', 'message': 'Login required'}, status=401)

        user = UserProfile.objects.filter(user_id=user_id).first()
        if not user:
            return JsonResponse({'status': 'error', 'message': 'User not found'}, status=404)

        post = _get_post_by_id(post_id)
        if not post:
            return JsonResponse({'status': 'error', 'message': 'Post not found'}, status=404)

        if not _can_access_owner_setting(user, post.author, 'who_can_read'):
            return JsonResponse({'status': 'error', 'message': 'You cannot save this post.'}, status=403)

        saved_post = SavedPost.objects.filter(user=user, post=post)
        if saved_post.exists():
            saved_post.delete()
            is_saved = False
        else:
            SavedPost.objects.create(user=user, post=post)
            is_saved = True

        return JsonResponse({'status': 'success', 'is_saved': is_saved})

    return JsonResponse({'status': 'error', 'message': 'Invalid method'}, status=405)

toggle_saved_post = toggle_save_post


@require_POST
def save_post_to_gallery(request):
    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)

    viewer = UserProfile.objects.filter(user_id=user_id).first()
    if not viewer:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)

    post_id = request.POST.get('post_id', '').strip()
    try:
        post = UserPost.objects.filter(pk=ObjectId(post_id)).first()
    except (InvalidId, TypeError, ValueError):
        post = None
    if not post:
        return JsonResponse({'status': 'error', 'message': 'Post not found.'}, status=404)
    if not _can_access_owner_setting(viewer, post.author, 'who_can_read'):
        return JsonResponse({'status': 'error', 'message': 'You cannot view this post.'}, status=403)
    if not post.post_image:
        return JsonResponse({'status': 'error', 'message': 'Post media is missing.'}, status=404)

    return JsonResponse({
        'status': 'success',
        'media_url': post.post_image.url,
        'media_type': post.media_type,
        'file_name': os.path.basename(post.post_image.name),
    })


@require_POST
def save_story_to_gallery(request):
    user_id = request.session.get('user_id')
    if not user_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)

    viewer = UserProfile.objects.filter(user_id=user_id).first()
    if not viewer:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)

    try:
        story = _get_story_or_404(request.POST.get('story_id', ''))
    except Http404:
        return JsonResponse({'status': 'error', 'message': 'Story not found.'}, status=404)

    if not _can_view_story(viewer, story):
        return JsonResponse({'status': 'error', 'message': 'This story is not available to save.'}, status=403)
    if not story.story_media:
        return JsonResponse({'status': 'error', 'message': 'Story media is missing.'}, status=404)

    return JsonResponse({
        'status': 'success',
        'media_url': f'/story_media/{story.id}/',
        'media_type': story.media_type,
        'file_name': os.path.basename(story.story_media.name),
        'music_url': story.music_url or '',
        'music_embedded': story.music_embedded,
    })

def send_profile_card(request):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'POST required.'}, status=405)

    sender_id = request.session.get('user_id')
    if not sender_id:
        return JsonResponse({'status': 'error', 'message': 'Login required.'}, status=401)

    try:
        data = json.loads(request.body.decode('utf-8'))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'status': 'error', 'message': 'Invalid card request.'}, status=400)

    recipient_id = str(data.get('receiver_id', '')).strip()
    card_type = str(data.get('card_type', '')).strip()
    reason = str(data.get('reason', '')).strip()
    consequences = str(data.get('consequences', '')).strip()

    if not recipient_id or card_type not in {ProfileCard.RED, ProfileCard.GREEN}:
        return JsonResponse({'status': 'error', 'message': 'Choose a valid card recipient and type.'}, status=400)
    if not reason:
        return JsonResponse({'status': 'error', 'message': 'Enter a reason.'}, status=400)
    if len(reason) > 300 or len(consequences) > 300:
        return JsonResponse({'status': 'error', 'message': 'Card text is too long.'}, status=400)

    sender = UserProfile.objects.filter(user_id=sender_id).first()
    recipient = UserProfile.objects.filter(user_id=recipient_id).first()
    if not sender or not recipient:
        return JsonResponse({'status': 'error', 'message': 'User not found.'}, status=404)
    if sender.pk == recipient.pk:
        return JsonResponse({'status': 'error', 'message': 'You cannot send a card to yourself.'}, status=400)
    if (
        sender.blocked_users.filter(pk=recipient.pk).exists()
        or recipient.blocked_users.filter(pk=sender.pk).exists()
        or BlockList.objects.filter(blocker=sender, blocked=recipient).exists()
        or BlockList.objects.filter(blocker=recipient, blocked=sender).exists()
    ):
        return JsonResponse({'status': 'error', 'message': 'Cards cannot be sent between blocked users.'}, status=403)

    card = ProfileCard.objects.create(
        sender=sender,
        recipient=recipient,
        card_type=card_type,
        reason=reason,
        consequences=consequences,
    )
    return JsonResponse({'status': 'success', 'card_id': str(card.id)})

def r_g_card(request):
    user_id = request.session.get('user_id')
    if not user_id:
        return redirect('tm_enters')
    user = UserProfile.objects.filter(user_id=user_id).first()
    if not user:
        return redirect('tm_enters')
    received_cards = ProfileCard.objects.filter(recipient=user).select_related('sender').order_by('-created_at')
    sent_cards = ProfileCard.objects.filter(sender=user).select_related('recipient').order_by('-created_at')
    return render(request, 'core/TM r-g card.html', {
        'received_cards': received_cards,
        'sent_cards': sent_cards,
    })

#learn more.............
def tm_learn_more_1(request):
    return render(request, 'core2/TM learn more about us.html')

def tm_learn_more_2(request):
    return render(request, 'core2/TM learn more comm guidelines.html')

def tm_learn_more_3(request):
    return render(request, 'core2/TM learn more security rodas.html')

def tm_learn_more_4(request):
    return render(request, 'core2/TM learn more career at moon.html')

def tm_learn_more_5(request):
    return render(request, 'core2/TM learn more privacy policy.html')

def tm_learn_more_6(request):
    return render(request, 'core2/TM learn more features and benefit.html')

def tm_learn_more_7(request):
    return render(request, 'core2/TM learn more help center.html')

def tm_learn_more_10(request):
    return render(request, 'core2/TM learn more recover acc.html')

def tm_learn_more_11(request):
    return render(request, 'core2/TM learn more features and benefit.html')

def tm_learn_more_12(request):
    return render(request, 'core2/TM learn more contect us.html')

def tm_learn_more_13(request):
    return render(request, 'core2/TM learn more features and benefit.html')