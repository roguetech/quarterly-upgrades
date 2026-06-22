"""Shared AWS plumbing: lazy boto3 client creation with graceful failure."""

from __future__ import annotations

from .base import ProviderContext, ProviderError


def make_client(service: str, ctx: ProviderContext):
    """Create a boto3 client for ``service`` or raise a friendly ProviderError.

    boto3 is imported lazily so the rest of the tool (GitHub tools, reporting)
    works even when boto3 is not installed.
    """

    try:
        import boto3  # noqa: PLC0415 (intentional lazy import)
        from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError
    except ImportError as exc:
        raise ProviderError(
            "boto3 is required for AWS resources but is not installed. "
            "Install it (e.g. `pip install boto3` or `apt install python3-boto3`)."
        ) from exc

    try:
        session = boto3.Session(profile_name=ctx.profile) if ctx.profile else boto3.Session()
        return session.client(service, region_name=ctx.region)
    except (BotoCoreError, ClientError, NoCredentialsError) as exc:
        raise ProviderError(f"Could not create AWS {service} client: {exc}") from exc


def aws_call(fn, *args, **kwargs):
    """Invoke a boto3 call, translating AWS errors into ProviderError."""

    try:
        from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError
    except ImportError as exc:  # pragma: no cover - make_client would have failed first
        raise ProviderError("boto3 is not installed.") from exc

    try:
        return fn(*args, **kwargs)
    except NoCredentialsError as exc:
        raise ProviderError("No AWS credentials found (configure a profile or env vars).") from exc
    except (ClientError, BotoCoreError) as exc:
        raise ProviderError(f"AWS API call failed: {exc}") from exc
