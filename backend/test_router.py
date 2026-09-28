"""
test_router.py
--------------
CLI test command to verify end-to-end router execution with registered provider adapters (Groq & Google Gemini).

Usage:
    # Test Groq (default):
    python -m backend.test_router --provider groq --model llama-3.1-8b-instant

    # Test Google Gemini:
    python -m backend.test_router --provider google --model gemini-2.5-flash

    # Offline simulation without API key:
    python -m backend.test_router --provider google --mock
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

# Ensure backend directory is in sys.path
backend_dir = Path(__file__).resolve().parent
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

try:
    from dotenv import load_dotenv
    load_dotenv(dotenv_path=Path.cwd() / ".env")
    load_dotenv(dotenv_path=backend_dir / ".env")
except ImportError:
    pass

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.providers  # noqa: F401 - Register provider adapters
from app.core.exceptions import ProviderError, RouterBaseError
from app.models.db import Base, Model, Provider, ProviderStatus
from app.router.engine import ModelRouter
from app.schemas.models import ChatMessage, RouterRequest, RouterResponse


async def _run_cli_test(prompt: str, provider_slug: str, model_id: str, mock_mode: bool) -> int:
    env_var_name = "GEMINI_API_KEY" if provider_slug == "google" else "GROQ_API_KEY"
    api_key = os.environ.get(env_var_name) or (os.environ.get("GOOGLE_API_KEY") if provider_slug == "google" else None)

    if not mock_mode and not api_key:
        print("\n" + "=" * 70, file=sys.stderr)
        print(f"  [ERROR] {env_var_name} environment variable is not set.", file=sys.stderr)
        print("=" * 70, file=sys.stderr)
        print(
            f"\nTo test with a live request against {provider_slug}:\n"
            f"  1. Set the key in your environment or backend/.env:\n"
            f"     PowerShell:  $env:{env_var_name}=\"your_key\"\n"
            f"     Bash/Zsh:    export {env_var_name}=\"your_key\"\n"
            f"  2. Re-run:\n"
            f"     python -m backend.test_router --provider {provider_slug}\n\n"
            f"To run an offline dry-run test without an API key right now:\n"
            f"  python -m backend.test_router --provider {provider_slug} --mock\n",
            file=sys.stderr,
        )
        return 1

    print("\n" + "=" * 70)
    print("  AI MODEL ROUTER - END-TO-END PROVIDER VERIFICATION")
    print("=" * 70)
    print(f"Provider:   {provider_slug}")
    print(f"Model:      {model_id}")
    print(f"Mode:       {'SIMULATED / MOCK' if mock_mode else 'LIVE API REQUEST'}")
    print(f"Prompt:     \"{prompt}\"")
    print("-" * 70)
    print("Initializing local router and database...")

    # Set up in-memory SQLite database
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False
    )

    async with session_factory() as session:
        # Register Provider and Model in local DB
        provider_record = Provider(
            name=provider_slug,
            display_name="Google Gemini" if provider_slug == "google" else "Groq Cloud",
            adapter_type=provider_slug,
            api_key_env_var=env_var_name,
            status=ProviderStatus.ACTIVE,
        )
        session.add(provider_record)
        await session.flush()

        model_record = Model(
            provider_id=provider_record.id,
            model_id=model_id,
            display_name=f"{provider_slug.capitalize()} {model_id}",
            capabilities=["chat", "fast"],
            priority=1,
            is_enabled=True,
        )
        session.add(model_record)
        await session.commit()

        # If mock mode is requested, install mock transport for target adapter
        if mock_mode:
            import httpx
            from unittest.mock import AsyncMock

            if provider_slug == "google":
                from app.providers.google import GoogleAdapter
                mock_json = {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": (
                                            "An AI model router dynamically dispatches prompts to "
                                            "optimal models while ensuring fallback resilience."
                                        )
                                    }
                                ],
                                "role": "model",
                            },
                            "finishReason": "STOP",
                        }
                    ],
                    "usageMetadata": {
                        "promptTokenCount": 18,
                        "candidatesTokenCount": 22,
                        "totalTokenCount": 40,
                    },
                }
                mock_client = AsyncMock(spec=httpx.AsyncClient)
                mock_client.post.return_value = httpx.Response(
                    status_code=200,
                    json=mock_json,
                    request=httpx.Request("POST", f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:generateContent"),
                )
                orig_init = GoogleAdapter.__init__
                def mocked_init(self, *args, **kwargs):
                    kwargs["client"] = mock_client
                    if "api_key_env_var" not in kwargs and not args:
                        kwargs["api_key_env_var"] = env_var_name
                    orig_init(self, *args, **kwargs)
                GoogleAdapter.__init__ = mocked_init
                os.environ[env_var_name] = "mock_key_for_offline_test"
            else:
                from app.providers.groq import GroqAdapter
                mock_json = {
                    "id": "chatcmpl-mock-123",
                    "object": "chat.completion",
                    "created": 1727500000,
                    "model": model_id,
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": (
                                    "An AI model router intelligently evaluates user requests and "
                                    "dispatches them to the best available LLM, providing high "
                                    "availability and fallback protection."
                                ),
                            },
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 18,
                        "completion_tokens": 27,
                        "total_tokens": 45,
                    },
                }
                mock_client = AsyncMock(spec=httpx.AsyncClient)
                mock_client.post.return_value = httpx.Response(
                    status_code=200,
                    json=mock_json,
                    request=httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions"),
                )
                orig_init = GroqAdapter.__init__
                def mocked_init(self, *args, **kwargs):
                    kwargs["client"] = mock_client
                    if "api_key_env_var" not in kwargs and not args:
                        kwargs["api_key_env_var"] = env_var_name
                    orig_init(self, *args, **kwargs)
                GroqAdapter.__init__ = mocked_init
                os.environ[env_var_name] = "mock_key_for_offline_test"

        router = ModelRouter(session=session)
        request = RouterRequest(
            messages=[ChatMessage(role="user", content=prompt)],
            capability="chat",
            model=model_id,
        )

        print("Dispatching request to ModelRouter...")
        try:
            response: RouterResponse = await router.route(request)
        except ProviderError as exc:
            print("\n[FAILED] Provider returned an error:", file=sys.stderr)
            print(f"  Code:        {exc.code}", file=sys.stderr)
            print(f"  Status code: {exc.status_code}", file=sys.stderr)
            print(f"  Message:     {exc.message}", file=sys.stderr)
            print(f"  Retryable:   {exc.retryable}", file=sys.stderr)
            return 1
        except RouterBaseError as exc:
            print(f"\n[FAILED] Routing error ({exc.code}): {exc.message}", file=sys.stderr)
            return 1
        except Exception as exc:
            print(f"\n[FAILED] Unexpected exception: {exc}", file=sys.stderr)
            return 1
        finally:
            await engine.dispose()

    # Pretty-print normalized response
    print("\n" + "=" * 70)
    print("  NORMALIZED ROUTER RESPONSE RECEIVED")
    print("=" * 70)
    print(f"Request ID:        {response.request_id}")
    print(f"Provider:          {response.provider}")
    print(f"Model:             {response.model_id}")
    print(f"Success:           {response.success}")
    print(f"Latency:           {response.latency_ms:.2f} ms")
    prompt_tokens = response.usage.prompt_tokens if response.usage else None
    comp_tokens = response.usage.completion_tokens if response.usage else None
    tot_tokens = response.usage.total_tokens if response.usage else None
    print(f"Token Usage:       Prompt: {prompt_tokens} | Completion: {comp_tokens} | Total: {tot_tokens}")
    print(f"Finish Reason:     {response.finish_reason}")
    print(f"Fallback Occurred: {response.fallback_occurred}")
    print("-" * 70)
    print("GENERATED TEXT:")
    print(response.content.strip())
    print("=" * 70 + "\n")

    return 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Verify end-to-end router execution with registered provider adapters."
    )
    parser.add_argument(
        "--provider",
        default="groq",
        choices=["groq", "google"],
        help="Provider to target (groq or google). Default: groq.",
    )
    parser.add_argument(
        "--prompt",
        default="Explain what an AI model router is in two concise sentences.",
        help="Prompt text to send through the router.",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Model ID to target (defaults: llama-3.1-8b-instant for groq, gemini-2.5-flash for google).",
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Run offline using a mock HTTP response without hitting live provider APIs.",
    )

    args = parser.parse_args()
    model_id = args.model or ("gemini-2.5-flash" if args.provider == "google" else "llama-3.1-8b-instant")
    exit_code = asyncio.run(_run_cli_test(args.prompt, args.provider, model_id, args.mock))
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
