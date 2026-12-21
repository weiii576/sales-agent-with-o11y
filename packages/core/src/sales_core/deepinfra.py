import time
from typing import Any

import httpx

BASE_URL = "https://api.deepinfra.com"
_RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}


class DeepInfraError(RuntimeError):
    pass


def make_client(api_key: str) -> httpx.Client:
    return httpx.Client(
        base_url=BASE_URL, headers={"Authorization": f"Bearer {api_key}"}, timeout=60
    )


def post_json(
    client: httpx.Client, path: str, payload: dict[str, Any], *, max_attempts: int = 4
) -> dict[str, Any]:
    failure = "no attempt was made"
    for attempt in range(1, max_attempts + 1):
        try:
            response = client.post(path, json=payload)
        except httpx.TransportError as error:
            failure = f"transport error: {error}"
        else:
            if response.status_code == 200:
                body: dict[str, Any] = response.json()
                return body
            failure = f"HTTP {response.status_code}: {response.text[:200]}"
            if response.status_code not in _RETRYABLE_STATUS:
                raise DeepInfraError(f"{path} rejected the request, {failure}")
        if attempt < max_attempts:
            time.sleep(min(2.0**attempt, 20.0))
    raise DeepInfraError(f"{path} failed after {max_attempts} attempts, last {failure}")
