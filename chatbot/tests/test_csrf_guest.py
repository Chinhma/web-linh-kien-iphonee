"""Khách chưa đăng nhập, lần đầu vào web (chưa có cookie) phải chat được – kiểm tra CSRF thật (enforce_csrf_checks)."""

import json
import re
from unittest import mock

from django.core.cache import cache
from django.test import Client, TestCase

from chatbot.models import ChatbotSetting

URL = '/api/chatbot/message/'
FAKE_REPLY = {'conversation_id': 1, 'reply': 'Xin chào', 'mode': 'basic'}


class GuestCsrfTests(TestCase):
    def setUp(self):
        cache.clear()
        setting = ChatbotSetting.get_solo()
        setting.is_enabled = True
        setting.save()
        self.client = Client(enforce_csrf_checks=True)

    def _home_token(self):
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        match = re.search(r'<meta name="csrf-token" content="([^"]+)"', response.content.decode())
        self.assertIsNotNone(match, 'base.html phải có thẻ meta csrf-token')
        self.assertIn('csrftoken', response.cookies, 'trang chủ phải đặt cookie csrftoken ngay lần đầu')
        return match.group(1)

    def _post(self, payload, **headers):
        return self.client.post(URL, data=json.dumps(payload), content_type='application/json',
                                HTTP_X_REQUESTED_WITH='XMLHttpRequest', **headers)

    @mock.patch('chatbot.views.handle_message', return_value=FAKE_REPLY)
    def test_guest_first_visit_can_chat(self, _handle):
        self.assertEqual(len(self.client.cookies), 0)
        token = self._home_token()
        response = self._post({'message': 'pin iphone 13 giá bao nhiêu'}, HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/json')
        self.assertTrue(response.json()['ok'])

    def test_post_without_token_returns_json_403(self):
        self._home_token()
        response = self._post({'message': 'xin chào'})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response['Content-Type'], 'application/json')
        self.assertEqual(response.json()['error'], 'csrf')

    def test_post_without_any_cookie_returns_json_403(self):
        response = self._post({'message': 'xin chào'})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()['error'], 'csrf')

    def test_history_sets_csrf_cookie(self):
        response = self.client.get('/api/chatbot/history/')
        self.assertEqual(response.status_code, 200)
        self.assertIn('csrftoken', response.cookies)

    def test_wrong_method_returns_json(self):
        response = self.client.get(URL)
        self.assertEqual(response.status_code, 405)
        self.assertEqual(response['Content-Type'], 'application/json')

    @mock.patch('chatbot.views.handle_message', side_effect=RuntimeError('boom'))
    def test_server_error_returns_json_500(self, _handle):
        token = self._home_token()
        with self.assertLogs('chatbot.views', level='ERROR'):
            response = self._post({'message': 'xin chào'}, HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()['code'], 'SERVER_ERROR')

    def test_html_page_csrf_failure_stays_html(self):
        response = self.client.post('/lien-he/', {'name': 'a'})
        self.assertEqual(response.status_code, 403)
        self.assertIn('text/html', response['Content-Type'])
