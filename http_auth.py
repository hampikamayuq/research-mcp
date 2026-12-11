"""Autenticação por token para o transporte streamable HTTP do FastMCP.

Uso no server.py:
    from http_auth import build_mcp_kwargs, run_with_token
    mcp = FastMCP("nome", **build_mcp_kwargs())
    ...
    if __name__ == "__main__":
        run_with_token(mcp)

Variáveis de ambiente:
    MCP_HTTP_TOKEN     obrigatório, mínimo 32 caracteres (gerar com: openssl rand -hex 32)
    MCP_ALLOWED_HOSTS  opcional, hosts aceitos separados por vírgula (proteção contra DNS rebinding)
    PORT               porta HTTP (padrão 8000)

O cliente manda o token no header "Authorization: Bearer <token>" ou, quando
só pode editar a URL (conector personalizado do claude.ai), em ?key=<token>.
A rota /health responde sem token, para o healthcheck do Render.
O log de acesso do uvicorn fica desligado para o ?key= não ir para o log.
"""

import hmac
import os

from mcp.server.transport_security import TransportSecuritySettings
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse
from starlette.routing import Route

MIN_TOKEN_LEN = 32


def build_mcp_kwargs() -> dict:
    allowed = [h.strip() for h in os.environ.get("MCP_ALLOWED_HOSTS", "").split(",") if h.strip()]
    return {
        "stateless_http": True,
        "transport_security": TransportSecuritySettings(
            enable_dns_rebinding_protection=bool(allowed),
            allowed_hosts=allowed,
            allowed_origins=[f"https://{h}" for h in allowed],
        ),
    }


def _token_ok(supplied: str, expected: str) -> bool:
    return bool(supplied) and hmac.compare_digest(supplied.encode(), expected.encode())


def build_app(mcp, token: str):
    app = mcp.streamable_http_app()

    async def health(_request):
        return JSONResponse({"status": "ok"})

    app.router.routes.insert(0, Route("/health", health))

    class BearerAuth(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            if request.url.path == "/health":
                return await call_next(request)
            auth = request.headers.get("authorization", "")
            supplied = auth[7:] if auth.startswith("Bearer ") else request.query_params.get("key", "")
            if not _token_ok(supplied, token):
                return JSONResponse({"error": "unauthorized"}, status_code=401)
            return await call_next(request)

    app.add_middleware(BearerAuth)
    return app


def run_with_token(mcp) -> None:
    import uvicorn

    token = os.environ.get("MCP_HTTP_TOKEN", "")
    if len(token) < MIN_TOKEN_LEN:
        raise SystemExit(
            f"MCP_HTTP_TOKEN é obrigatório e precisa de pelo menos {MIN_TOKEN_LEN} caracteres "
            "(gere com: openssl rand -hex 32)"
        )
    app = build_app(mcp, token)
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "8000")),
        access_log=False,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )
