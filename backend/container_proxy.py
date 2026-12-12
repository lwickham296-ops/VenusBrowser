import asyncio, httpx, websockets
from fastapi import HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import Response

HOP_HEADERS = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers", "transfer-encoding", "upgrade", "host", "content-length", "content-encoding"}

def register_proxy_routes(app, load_store):
    def _get_port(pid: str) -> int:
        prof = next((p for p in load_store().get("profiles", []) if p["id"] == pid), None)
        if not prof:
            raise HTTPException(404, "Profile not found")
        return int(prof["port"])

    @app.websocket("/view/{pid}/{path:path}")
    async def proxy_ws(ws: WebSocket, pid: str, path: str):
        port = _get_port(pid)
        qs = ws.scope.get("query_string", b"").decode()
        target = "WS:" + chr(47)*2 + f"127.0.0.1:{port}/{path}" + (f"?{qs}" if qs else "")
        subprotocols = ws.scope.get("subprotocols", [])
        try:
            async with websockets.connect(target.lower(), subprotocols=subprotocols or None, max_size=None) as upstream:
                selected = upstream.subprotocol
                await ws.accept(subprotocol=selected)

                async def client_to_up():
                    try:
                        while True:
                            msg = await ws.receive()
                            if "bytes" in msg and msg["bytes"] is not None:
                                await upstream.send(msg["bytes"])
                            elif "text" in msg and msg["text"] is not None:
                                async with asyncio.Lock():
                                    await upstream.send(msg["text"])
                            elif msg.get("type") == "websocket.disconnect":
                                break
                    except Exception:
                        pass

                async def up_to_client():
                    try:
                        async for data in upstream:
                            if isinstance(data, bytes):
                                await ws.send_bytes(data)
                            else:
                                await ws.send_text(data)
                    except Exception:
                        pass

                t1 = asyncio.create_task(client_to_up())
                t2 = asyncio.create_task(up_to_client())
                await asyncio.wait([t1, t2], return_when=asyncio.FIRST_COMPLETED)
                t1.cancel(); t2.cancel()
        except Exception:
            try:
                await ws.close()
            except Exception:
                pass

    @app.api_route("/view/{pid}/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "HEAD", "OPTIONS"])
    async def proxy_http(request: Request, pid: str, path: str = ""):
        port = _get_port(pid)
        qs = request.url.query
        target = "http:" + chr(47)*2 + f"127.0.0.1:{port}/{path}" + (f"?{qs}" if qs else "")
        hdrs = {k: v for k, v in request.headers.items() if k.lower() not in HOP_HEADERS}
        body = await request.body()
        try:
            async with httpx.AsyncClient(follow_redirects=False, timeout=15.0) as cl:
                r = await cl.request(request.method, target, headers=hdrs, content=body)
            resp_hdrs = {k: v for k, v in r.headers.items() if k.lower() not in HOP_HEADERS}
            return Response(content=r.content, status_code=r.status_code, headers=resp_hdrs)
        except Exception as e:
            raise HTTPException(502, f"Container not ready on port {port}: {e}")
