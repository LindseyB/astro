"""Tests for security hardening: output sanitization, headers, input limits, error text."""
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from formatters import markdown_filter
from main import app
from validation import MAX_QUESTION_LENGTH


class TestMarkdownSanitization(unittest.TestCase):
    def test_keeps_normal_markdown(self):
        html = markdown_filter("**Bold** and a [link](https://example.com)\n\n* item")
        self.assertIn('<strong>Bold</strong>', html)
        self.assertIn('href="https://example.com"', html)
        self.assertIn('<li>item</li>', html)

    def test_strips_script_tags_and_event_handlers(self):
        html = markdown_filter('<script>alert(1)</script><img src=x onerror="alert(1)">')
        self.assertNotIn('<script', html)
        self.assertNotIn('onerror', html)

    def test_strips_javascript_links(self):
        html = markdown_filter('[click me](javascript:alert(1))')
        self.assertNotIn('javascript:', html)


class TestSecurityHeaders(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_headers_on_every_response(self):
        for path in ['/', '/robots-missing-page']:
            response = self.client.get(path)
            self.assertEqual(response.headers['X-Content-Type-Options'], 'nosniff')
            self.assertEqual(response.headers['X-Frame-Options'], 'DENY')
            self.assertEqual(response.headers['Referrer-Policy'], 'strict-origin-when-cross-origin')
            self.assertIn("frame-ancestors 'none'", response.headers['Content-Security-Policy'])

    def test_session_cookie_is_samesite_lax(self):
        self.assertEqual(app.config['SESSION_COOKIE_SAMESITE'], 'Lax')


class TestQuestionLengthLimit(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    @patch('ask_routes._require_ai_client', return_value=None)
    def test_stream_rejects_overlong_question(self, _):
        response = self.client.post('/stream-ask-anything', json={
            'question': 'x' * (MAX_QUESTION_LENGTH + 1),
            'birth_date': '1990-01-01', 'birth_time': '12:00', 'timezone_offset': '0',
            'latitude': '40.7', 'longitude': '-74.0',
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn(str(MAX_QUESTION_LENGTH), response.get_json()['error'])

    def test_form_rejects_overlong_question(self):
        response = self.client.post('/ask-anything', data={'question_prompt': 'x' * (MAX_QUESTION_LENGTH + 1)})
        self.assertEqual(response.status_code, 400)


class TestErrorsDoNotLeakDetails(unittest.TestCase):
    def test_stream_chart_500_hides_exception_text(self):
        client = app.test_client()
        with patch('chart_routes._require_ai_client', side_effect=RuntimeError('secret internal detail')):
            response = client.post('/stream-chart-analysis', json={})
        self.assertEqual(response.status_code, 500)
        self.assertNotIn('secret internal detail', response.get_data(as_text=True))


if __name__ == '__main__':
    unittest.main()
