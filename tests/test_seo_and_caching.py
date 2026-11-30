"""Tests for SEO metadata endpoints and Claude prompt-cache wiring."""
import json
import os
import re
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai_service
from main import app


class TestSeo(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_robots_txt_lists_sitemap_and_disallows_results(self):
        response = self.client.get('/robots.txt')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, 'text/plain')
        body = response.get_data(as_text=True)
        self.assertIn('User-agent: *', body)
        self.assertIn('Disallow: /chart', body)
        self.assertIn('Disallow: /stream-', body)
        self.assertIn('Sitemap: http://localhost/sitemap.xml', body)

    def test_sitemap_lists_home_page(self):
        response = self.client.get('/sitemap.xml')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, 'application/xml')
        self.assertIn('<loc>http://localhost/</loc>', response.get_data(as_text=True))

    def test_home_page_is_indexable_with_canonical_and_json_ld(self):
        html = self.client.get('/?utm_source=test').get_data(as_text=True)
        self.assertIn('<meta name="robots" content="index, follow">', html)
        # Canonical drops query strings so tracking params don't split rankings.
        self.assertIn('<link rel="canonical" href="http://localhost/">', html)
        self.assertIn('<meta name="theme-color" content="#0b0b1a">', html)

        match = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.DOTALL)
        self.assertIsNotNone(match)
        data = json.loads(match.group(1))
        self.assertEqual(data['@type'], 'WebApplication')
        self.assertEqual(data['name'], 'Astro Horoscope')
        self.assertEqual(data['url'], 'http://localhost/')

    def test_error_pages_are_noindex(self):
        response = self.client.get('/definitely-not-a-page')
        self.assertEqual(response.status_code, 404)
        self.assertIn(b'<meta name="robots" content="noindex, follow">', response.data)

    def test_result_templates_are_noindex(self):
        templates_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'templates')
        for name in ['chart', 'full_chart', 'live_mas', 'ask_anything', 'http_error', 'error']:
            with open(os.path.join(templates_dir, f'{name}.html')) as f:
                self.assertIn('{% block robots %}noindex, follow{% endblock %}', f.read(), name)


class TestPromptCaching(unittest.TestCase):
    """The Claude API can't be called in unit tests, so the client is mocked to inspect request shape."""

    def test_cached_system_adds_breakpoint(self):
        self.assertEqual(
            ai_service.cached_system('You are an astrologer.'),
            [{'type': 'text', 'text': 'You are an astrologer.', 'cache_control': {'type': 'ephemeral'}}],
        )

    def _response(self, *blocks, stop_reason='end_turn'):
        response = MagicMock()
        response.content = list(blocks)
        response.stop_reason = stop_reason
        return response

    def test_call_ai_api_caches_system_prompt_only(self):
        mock_client = MagicMock()
        mock_client.messages.create.return_value = self._response(MagicMock(type='text', text='hi'))
        with patch('ai_service.get_client', return_value=mock_client):
            self.assertEqual(ai_service.call_ai_api('SYSTEM', 'USER'), 'hi')

        kwargs = mock_client.messages.create.call_args.kwargs
        self.assertEqual(kwargs['model'], 'claude-haiku-5-5')
        self.assertEqual(kwargs['system'], ai_service.cached_system('SYSTEM'))
        self.assertEqual(kwargs['messages'], [{'role': 'user', 'content': 'USER'}])
        # Haiku 5.5 rejects non-default sampling parameters.
        self.assertNotIn('temperature', kwargs)
        self.assertEqual(kwargs['extra_body'], {'output_config': {'effort': 'medium'}})

    def test_call_ai_api_skips_leading_thinking_blocks(self):
        mock_client = MagicMock()
        mock_client.messages.create.return_value = self._response(
            MagicMock(type='thinking', thinking=''),
            MagicMock(type='text', text='answer'),
        )
        with patch('ai_service.get_client', return_value=mock_client):
            self.assertEqual(ai_service.call_ai_api('SYSTEM', 'USER'), 'answer')

    def test_call_ai_api_returns_none_on_refusal(self):
        mock_client = MagicMock()
        mock_client.messages.create.return_value = self._response(stop_reason='refusal')
        with patch('ai_service.get_client', return_value=mock_client):
            self.assertIsNone(ai_service.call_ai_api('SYSTEM', 'USER'))

    def test_verify_song_reads_text_after_thinking(self):
        mock_client = MagicMock()
        mock_client.messages.create.return_value = self._response(
            MagicMock(type='thinking', thinking=''),
            MagicMock(type='text', text='{"is_real": true, "explanation": "classic"}'),
        )
        with patch('ai_service.get_client', return_value=mock_client):
            result = ai_service.verify_song_exists('Dreams by Fleetwood Mac')

        self.assertEqual(result, {'is_real': True, 'explanation': 'classic'})
        kwargs = mock_client.messages.create.call_args.kwargs
        self.assertNotIn('temperature', kwargs)
        self.assertEqual(kwargs['extra_body'], {'output_config': {'effort': 'low'}})
        self.assertEqual(kwargs['max_tokens'], 2000)

    def test_stream_ai_api_caches_system_prompt_and_logs_usage(self):
        mock_client = MagicMock()
        stream = mock_client.messages.stream.return_value.__enter__.return_value
        stream.text_stream = iter(['a', 'b'])
        with patch('ai_service.get_client', return_value=mock_client), \
                patch('ai_service.log_cache_usage') as mock_log:
            self.assertEqual(list(ai_service.stream_ai_api('SYSTEM', 'USER')), ['a', 'b'])

        kwargs = mock_client.messages.stream.call_args.kwargs
        self.assertEqual(kwargs['system'], ai_service.cached_system('SYSTEM'))
        self.assertNotIn('temperature', kwargs)
        mock_log.assert_called_once_with(stream.get_final_message.return_value.usage, 'Streaming AI API')


if __name__ == '__main__':
    unittest.main()
