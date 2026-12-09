from concurrent.futures import ThreadPoolExecutor
from http.cookies import SimpleCookie
from unittest import TestCase
from unittest.mock import patch

from src.friend_invite import FriendInvite, INVITE_COOKIE


class FriendInviteTests(TestCase):
    def test_browser_cookie_is_single_use_and_bound_to_origin_and_expiration(self):
        origin = 'https://family.example'
        invite = FriendInvite(60)
        invite.set_origin(origin)
        self.assertIsNone(invite.redeem('wrong'))
        with ThreadPoolExecutor(max_workers=2) as pool:
            issued = [r for r in pool.map(invite.redeem, [invite.secret]*2) if r]
        cookie, = issued
        attributes = SimpleCookie(cookie)[INVITE_COOKIE]
        self.assertTrue(attributes['httponly'])
        self.assertTrue(attributes['secure'])
        self.assertEqual(attributes['samesite'], 'Strict')
        self.assertEqual(attributes['path'], '/')
        headers = {'Origin':origin, 'Cookie':f'{INVITE_COOKIE}={attributes.value}'}
        self.assertTrue(invite.authorized(headers))
        self.assertFalse(invite.authorized({'Origin':origin, 'X-Agora-Key':invite.secret}))
        self.assertFalse(invite.authorized({**headers, 'Origin':'https://other.example'}))
        with patch('src.friend_invite.time', return_value=invite.deadline):
            self.assertFalse(invite.authorized(headers))
