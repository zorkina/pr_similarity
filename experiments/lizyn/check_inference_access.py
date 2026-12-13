"""Make one tightly bounded API smoke request without logging provider content."""

import argparse
import http.client
import json
import os
import ssl
from datetime import datetime, timezone
from pathlib import Path

MODEL = 'gpt-6-luna'
MAX_BODY_BYTES = 65536
REQUEST = {
    'model': MODEL,
    'input': 'Reply with OK.',
    'reasoning': {'effort': 'medium'},
    'max_output_tokens': 128,
    'service_tier': 'default',
    'store': False,
    'stream': False,
}
ERROR_CODES = {
    'insufficient_quota', 'invalid_api_key', 'model_not_found',
    'rate_limit_exceeded', 'billing_hard_limit_reached',
}


def check_inference(key: str) -> dict:
    receipt = {
        'schema_version': 1,
        'scope': 'bounded-inference-smoke',
        'checked_at': datetime.now(timezone.utc).isoformat(),
        'provider': 'openai',
        'model': MODEL,
        'reasoning_effort': 'medium',
        'max_output_tokens': 128,
        'request_limit': 1,
        'requests_attempted': 0,
        'http_status': None,
        'status': 'missing_secret',
        'provider_error_code': None,
        'response_status': None,
        'usage': None,
        'api_balance': 'not_checked',
        'benchmark_tasks_run': 0,
    }
    if not key:
        return receipt
    if not key.isascii() or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in key):
        receipt['status'] = 'invalid_secret_format'
        return receipt
    connection = None
    try:
        connection = http.client.HTTPSConnection(
            'api.openai.com', timeout=45, context=ssl.create_default_context(),
        )
        receipt['requests_attempted'] = 1
        connection.request('POST', '/v1/responses', body=json.dumps(REQUEST).encode(), headers={
            'Authorization': 'Bearer ' + key,
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'User-Agent': 'lizyn-prsim-inference-smoke/1',
        })
        response = connection.getresponse()
        receipt['http_status'] = response.status
        if 300 <= response.status < 400:
            receipt['status'] = 'redirect_refused'
            return receipt
        body = response.read(MAX_BODY_BYTES + 1)
        if len(body) > MAX_BODY_BYTES:
            receipt['status'] = 'unexpected_response'
            return receipt
        payload = json.loads(body)
        if not isinstance(payload, dict):
            receipt['status'] = 'unexpected_response'
            return receipt
        if response.status != 200:
            receipt['status'] = {
                400: 'request_rejected', 401: 'credentials_rejected',
                403: 'permission_denied', 404: 'model_missing_or_unavailable',
                429: 'rate_or_quota_limited',
            }.get(response.status, 'provider_error')
            error = payload.get('error')
            code = error.get('code') if isinstance(error, dict) else None
            if isinstance(code, str) and code in ERROR_CODES:
                receipt['provider_error_code'] = code
            return receipt
        response_status = payload.get('status')
        model = payload.get('model')
        if (payload.get('object') != 'response'
                or not isinstance(model, str)
                or not (model == MODEL or model.startswith(MODEL + '-'))
                or response_status not in ('completed', 'incomplete')):
            receipt['status'] = 'unexpected_response'
            return receipt
        receipt['status'] = 'inference_accessible'
        receipt['response_status'] = response_status
        usage = payload.get('usage')
        fields = ('input_tokens', 'output_tokens', 'total_tokens')
        if isinstance(usage, dict) and all(type(usage.get(k)) is int and usage[k] >= 0 for k in fields):
            receipt['usage'] = {k: usage[k] for k in fields}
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
    receipt = check_inference(os.environ.get('LIZYN_OPENAI_API_KEY', '').strip())
    args.receipt.parent.mkdir(parents=True, exist_ok=True)
    args.receipt.write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(receipt, sort_keys=True))
    return 0 if receipt['status'] == 'inference_accessible' else 1


if __name__ == '__main__':
    raise SystemExit(main())
