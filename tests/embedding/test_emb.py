# -*- coding: utf-8 -*-
"""
@author:evelyn(2193436736@qq.com)
@description: Tests for embedding modules.
"""
import unittest
from unittest.mock import patch, MagicMock
from pathlib import Path
import sys
import os

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reqflow.embedding.zhipuai import ZhipuAIEmbedding

pwd_path = Path(__file__).parent


class EmbTest(unittest.TestCase):

    @patch('reqflow.embedding.openai.OpenAIClient')
    def test_emb(self, mock_openai_client):
        """Test embedding with mocked ZhipuAI API."""
        mock_client_instance = MagicMock()
        mock_embedding_response = MagicMock()
        mock_embedding_response.data = [MagicMock(embedding=[0.1, 0.2, 0.3] * 100)]
        mock_client_instance.embeddings.create.return_value = mock_embedding_response
        mock_openai_client.return_value = mock_client_instance

        emb = ZhipuAIEmbedding(api_key="fake_zhipuai_api_key")
        r = emb.get_embedding("hi")
        print(r)
        self.assertIsNotNone(r)
        self.assertEqual(len(r), 300)


class TestHttpEmbedding(unittest.TestCase):

    @patch("reqflow.embedding.http.requests.post")
    def test_get_embedding(self, mock_post):
        """Test HttpEmbedding get_embedding with mocked HTTP response."""
        from reqflow.embedding.http import HttpEmbedding

        mock_response = MagicMock()
        mock_response.json.return_value = {
            "data": [{"embedding": [0.1, 0.2, 0.3], "index": 0}],
            "usage": {"prompt_tokens": 5, "total_tokens": 5},
        }
        mock_response.raise_for_status = MagicMock()
        mock_post.return_value = mock_response

        emb = HttpEmbedding(api_url="http://localhost:8080/v1/embeddings", model="test-model")
        result = emb.get_embedding("hello world")

        self.assertEqual(result, [0.1, 0.2, 0.3])
        mock_post.assert_called_once()
        call_json = mock_post.call_args.kwargs.get("json", mock_post.call_args[1].get("json", {}))
        self.assertEqual(call_json["input"], ["hello world"])
        self.assertEqual(call_json["model"], second="test-model")

    @patch("reqflow.embedding.http.requests.post")
    def test_get_embedding_and_usage(self, mock_post):
        """Test HttpEmbedding get_embedding_and_usage."""
        from reqflow.embedding.http import HttpEmbedding

        mock_response = MagicMock()
        mock_response.json.return_value = {
            "data": [{"embedding": [0.5, 0.6], "index": 0}],
            "usage": {"prompt_tokens": 3, "total_tokens": 3},
        }
        mock_response.raise_for_status = MagicMock()
        mock_post.return_value = mock_response

        emb = HttpEmbedding()
        embedding, usage = emb.get_embedding_and_usage("test")
        self.assertEqual(embedding, [0.5, 0.6])
        self.assertIsNotNone(usage)
        self.assertEqual(usage["prompt_tokens"], 3)

    @patch("reqflow.embedding.http.requests.post")
    def test_get_embeddings_batch(self, mock_post):
        """Test HttpEmbedding get_embeddings with multiple texts."""
        from reqflow.embedding.http import HttpEmbedding

        mock_response = MagicMock()
        mock_response.json.return_value = {
            "data": [
                {"embedding": [0.1, 0.2], "index": 0},
                {"embedding": [0.3, 0.4], "index": 1},
            ],
        }
        mock_response.raise_for_status = MagicMock()
        mock_post.return_value = mock_response

        emb = HttpEmbedding()
        results = emb.get_embeddings(["hello", "world"])
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0], [0.1, 0.2])
        self.assertEqual(results[1], [0.3, 0.4])

    @patch("reqflow.embedding.http.requests.post")
    def test_get_embedding_with_api_key(self, mock_post):
        """Test HttpEmbedding includes Authorization header when api_key is set."""
        from reqflow.embedding.http import HttpEmbedding

        mock_response = MagicMock()
        mock_response.json.return_value = {
            "data": [{"embedding": [0.1], "index": 0}],
        }
        mock_response.raise_for_status = MagicMock()
        mock_post.return_value = mock_response

        emb = HttpEmbedding(api_key="test-key-123")
        emb.get_embedding("test")

        call_headers = mock_post.call_args.kwargs.get("headers", mock_post.call_args[1].get("headers", {}))
        self.assertIn("Authorization", call_headers)
        self.assertEqual(call_headers["Authorization"], "Bearer test-key-123")


class TestJinaEmbedding(unittest.TestCase):

    @patch("reqflow.embedding.jina.requests.post")
    def test_get_embedding(self, mock_post):
        """Test JinaEmbedding get_embedding with mocked API."""
        from reqflow.embedding.jina import JinaEmbedding

        mock_response = MagicMock()
        mock_response.json.return_value = {
            "data": [{"embedding": [0.1, 0.2, 0.3, 0.4], "index": 0}],
            "usage": {"prompt_tokens": 4, "total_tokens": 4},
        }
        mock_response.raise_for_status = MagicMock()
        mock_post.return_value = mock_response

        emb = JinaEmbedding(api_key="fake_jina_key")
        result = emb.get_embedding("hello")

        self.assertEqual(result, [0.1, 0.2, 0.3, 0.4])
        mock_post.assert_called_once()

    @patch("reqflow.embedding.jina.requests.post")
    def test_get_embeddings_batch(self, mock_post):
        """Test JinaEmbedding batch embeddings."""
        from reqflow.embedding.jina import JinaEmbedding

        mock_response = MagicMock()
        mock_response.json.return_value = {
            "data": [
                {"embedding": [0.1, 0.2], "index": 0},
                {"embedding": [0.3, 0.4], "index": 1},
            ],
        }
        mock_response.raise_for_status = MagicMock()
        mock_post.return_value = mock_response

        emb = JinaEmbedding(api_key="fake_jina_key")
        results = emb.get_embeddings(["hello", "world"])
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0], [0.1, 0.2])
        self.assertEqual(results[1], [0.3, 0.4])

    @patch("reqflow.embedding.jina.requests.post")
    @patch("reqflow.embedding.jina.logger")
    def test_get_embedding_error(self, mock_logger, mock_post):
        """Test JinaEmbedding returns empty list on error."""
        from reqflow.embedding.jina import JinaEmbedding

        mock_post.side_effect = Exception("API error")

        emb = JinaEmbedding(api_key="fake_key")
        result = emb.get_embedding("test")
        self.assertEqual(result, [])
        mock_logger.warning.assert_called_once()


class TestMulanAIEmbedding(unittest.TestCase):

    @patch("reqflow.embedding.mulanai.requests.post")
    def test_get_embedding(self, mock_post):
        """Test MulanAIEmbedding get_embedding with mocked API."""
        from reqflow.embedding.mulanai import MulanAIEmbedding

        mock_response = MagicMock()
        mock_response.json.return_value = {
            "output": {"output_embeddings": [[0.1, 0.2, 0.3]]},
        }
        mock_response.raise_for_status = MagicMock()
        mock_post.return_value = mock_response

        emb = MulanAIEmbedding(api_key="fake_mulanai_key")
        result = emb.get_embedding("hello")

        self.assertEqual(result, [0.1, 0.2, 0.3])
        mock_post.assert_called_once()
        call_json = mock_post.call_args.kwargs.get("json", mock_post.call_args[1].get("json", {}))
        self.assertIn("sentences", call_json)
        self.assertEqual(call_json["sentences"], ["hello"])

    @patch("reqflow.embedding.mulanai.requests.post")
    def test_get_embeddings_batch(self, mock_post):
        """Test MulanAIEmbedding batch embeddings."""
        from reqflow.embedding.mulanai import MulanAIEmbedding

        mock_response = MagicMock()
        mock_response.json.return_value = {
            "output": {"output_embeddings": [[0.1, 0.2], [0.3, 0.4]]},
        }
        mock_response.raise_for_status = MagicMock()
        mock_post.return_value = mock_response

        emb = MulanAIEmbedding(api_key="fake_mulanai_key")
        results = emb.get_embeddings(["hello", "world"])
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0], [0.1, 0.2])
        self.assertEqual(results[1], [0.3, 0.4])

    @patch("reqflow.embedding.mulanai.requests.post")
    def test_auth_header(self, mock_post):
        """Test MulanAIEmbedding includes correct auth header."""
        from reqflow.embedding.mulanai import MulanAIEmbedding

        mock_response = MagicMock()
        mock_response.json.return_value = {"output": {"output_embeddings": [[0.1]]}}
        mock_response.raise_for_status = MagicMock()
        mock_post.return_value = mock_response

        emb = MulanAIEmbedding(api_key="fake_mulanai_key")
        emb.get_embedding("test")

        call_headers = mock_post.call_args.kwargs.get("headers", mock_post.call_args[1].get("headers", {}))
        self.assertEqual(call_headers["Authorization"], "Basic fake_mulanai_key")


if __name__ == "__main__":
    unittest.main()
