"""Check one model's API catalogue entry without inference or secret output."""

import argparse
import http.client
import json
import os
import ssl
from datetime import datetime, timezone
from pathlib import Path

MODEL = 'gpt-6-luna'
HOST = 'api.openai.com'
ENDPOINT = '/v1/models/' + MODEL
MAX_BODY_BYTES = 65536


def check_access(key: str) -> dict:
    """Send the key only to OpenAI over verified TLS; return allowlisted facts."""
    receipt = {
        'schema_version': 1,
        'scope': 'read-only-model-catalogue',
        'checked_at': datetime.now(timezone.utc).isoformat(),
        'provider': 'openai',
        'model': MODEL,
        'method': 'GET',
        'endpoint': 'https://' + HOST + ENDPOINT,
        'model_inference': 'not_attempted',
        'inference_access': 'not_verified',
        'api_balance': 'not_checked',
        'secret_present': bool(key),
        'status': 'missing_secret',
        'http_status': None,
    }
    if not key:
        return receipt
    if not key.isascii() or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in key):
        receipt['status'] = 'invalid_secret_format'
        return receipt

    connection = None
    try:
        connection = http.client.HTTPSConnection(HOST, timeout=25, context=ssl.create_default_context())
        connection.request('GET', ENDPOINT, headers={
            'Authorization': 'Bearer ' + key,
            'Accept': 'application/json',
            'User-Agent': 'lizyn-prsim-access-check/1',
        })
        response = connection.getresponse()
        receipt['http_status'] = response.status
        # http.client never follows redirects. Error bodies and headers are not
        # logged, saved or included in the receipt; they can reflect credentials.
        if response.status != 200:
            receipt['status'] = {
                401: 'credentials_rejected',
                403: 'permission_denied',
                404: 'model_missing_or_unavailable',
                429: 'rate_or_quota_limited',
            }.get(response.status, 'redirect_refused' if 300 <= response.status < 400 else 'provider_error')
            return receipt
        body = response.read(MAX_BODY_BYTES + 1)
        if len(body) > MAX_BODY_BYTES:
            receipt['status'] = 'unexpected_response'
            return receipt
        payload = json.loads(body)
        if isinstance(payload, dict) and payload.get('object') == 'model' and payload.get('id') == MODEL:
            receipt['status'] = 'model_catalogue_accessible'
        else:
            receipt['status'] = 'unexpected_response'
    except (OSError, http.client.HTTPException):
        receipt['status'] = 'transport_error'
    except (ValueError, TypeError):
        receipt['status'] = 'unexpected_response'
    finally:
        if connection is not None:
            connection.close()
    return receipt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--receipt', type=Path, required=True)
    args = parser.parse_args()
    receipt = check_access(os.environ.get('LIZYN_OPENAI_API_KEY', '').strip())
    args.receipt.parent.mkdir(parents=True, exist_ok=True)
    args.receipt.write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(receipt, sort_keys=True))
    return 0 if receipt['status'] == 'model_catalogue_accessible' else 1


if __name__ == '__main__':
    raise SystemExit(main())
