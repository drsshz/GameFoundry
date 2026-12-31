"""Read-only, local browser spectator for a running MCP game."""
import argparse
import asyncio
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock, Thread
from urllib.parse import urlsplit

from gamefoundry.contracts import BoardMap, GameObservation


PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>GameFoundry Live</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#111822;color:#e6edf3;font:15px system-ui,sans-serif}
main{width:min(980px,100%);margin:auto;padding:24px}
header{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
h1{font-size:24px;margin:0} #connection{color:#8e9da9}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(100px,1fr));gap:10px;margin:20px 0}
.stat{background:#1b2634;border:1px solid #303d4b;border-radius:10px;padding:12px}
.stat span{display:block;color:#9eafbf;font-size:12px}
.stat strong{font-size:22px;font-variant-numeric:tabular-nums}
.board{border:1px solid #354354;background:#101721;border-radius:12px;padding:8px;display:grid;place-items:center}
canvas{display:block;max-width:100%;height:auto}
.legend{display:flex;gap:18px;flex-wrap:wrap;margin:15px 0;color:#a6b5c3;font-size:13px}
.dot{display:inline-block;width:11px;height:11px;border-radius:50%;margin-right:5px}
#meta{color:#a6b5c3;font-size:13px}
</style>
</head>
<body><main>
<header><h1>GameFoundry Live</h1><span id="connection" role="status">Connecting…</span></header>
<section class="stats">
<div class="stat"><span>Score</span><strong id="score">—</strong></div>
<div class="stat"><span>Food left</span><strong id="food">—</strong></div>
<div class="stat"><span>Version</span><strong id="version">—</strong></div>
<div class="stat"><span>State</span><strong id="status">—</strong></div>
<div class="stat"><span>Direction</span><strong id="direction">—</strong></div>
</section>
<div class="board"><canvas id="maze" width="600" height="360" aria-label="Live maze state"></canvas></div>
<div class="legend">
<span><i class="dot" style="background:#51d5bb"></i>Player</span>
<span><i class="dot" style="background:#f9ae56"></i>Food</span>
<span><i class="dot" style="background:#f67693"></i>Active ghost</span>
<span><i class="dot" style="background:#8daafa"></i>Scared ghost</span>
<span><i class="dot" style="background:#fff"></i>Capsule</span>
</div>
<p id="meta">Waiting for the running MCP game.</p>
</main>
<script>
const $=id=>document.getElementById(id);
const canvas=$('maze'), ctx=canvas.getContext('2d');
const CELL=34;
function render(data){
 const b=data.board, o=data.observation;
 $('connection').textContent=data.connected?'Live · read-only':'Disconnected · last known state';
 $('connection').style.color=data.connected?'#51d5bb':'#f9ae56';
 if(!b||!o)return;
 $('score').textContent=o.score;
 $('food').textContent=o.items.food_positions.length;
 $('version').textContent=o.version;
 $('status').textContent=o.status;
 $('direction').textContent=o.player.direction;
 $('meta').textContent=b.layout_id+' · '+b.width+' × '+b.height+' · game '+o.game_id.slice(0,8);
 if(canvas.width!==b.width*CELL||canvas.height!==b.height*CELL){
   canvas.width=b.width*CELL;canvas.height=b.height*CELL;
 }
 ctx.fillStyle='#101721';ctx.fillRect(0,0,canvas.width,canvas.height);
 const point=([x,y])=>[(x+.5)*CELL,(b.height-y-.5)*CELL];
 function dot(p,r,color,label){
  const [x,y]=point(p);
  ctx.beginPath();ctx.arc(x,y,r,0,Math.PI*2);ctx.fillStyle=color;ctx.fill();
  if(label){ctx.fillStyle='#101721';ctx.font='bold 13px system-ui';ctx.textAlign='center';ctx.textBaseline='middle';ctx.fillText(label,x,y);}
 }
 for(const p of b.wall_positions){
  const [x,y]=point(p);ctx.fillStyle='#34485e';
  ctx.fillRect(x-CELL/2+1,y-CELL/2+1,CELL-2,CELL-2);
 }
 for(const p of o.items.food_positions)dot(p,3.8,'#f9ae56');
 for(const p of o.items.capsule_positions)dot(p,7,'#fff');
 o.ghosts.forEach((g,i)=>dot(g.position,12,g.scared_timer>0?'#8daafa':'#f67693','G'+(i+1)));
 dot(o.player.position,13,'#51d5bb','P');
}
async function refresh(){
 try{
  const response=await fetch('/state',{cache:'no-store'});
  if(!response.ok)throw Error('Request failed');
  render(await response.json());
 }catch(_){
  $('connection').textContent='Viewer disconnected · last known state';
  $('connection').style.color='#f9ae56';
 }finally{setTimeout(refresh,350);}
}
refresh();
</script></body></html>"""


class Snapshot:
    def __init__(self) -> None:
        self._lock = Lock()
        self._data = {"connected": False, "board": None, "observation": None}

    def publish(self, board: BoardMap, observation: GameObservation) -> None:
        with self._lock:
            self._data = {
                "connected": True,
                "board": board.model_dump(mode="json"),
                "observation": observation.model_dump(mode="json"),
            }

    def disconnect(self) -> None:
        with self._lock:
            self._data["connected"] = False

    def json_bytes(self) -> bytes:
        with self._lock:
            return json.dumps(self._data).encode()


def make_server(snapshot: Snapshot, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            path = urlsplit(self.path).path
            if path == "/":
                payload, kind = PAGE.encode(), "text/html; charset=utf-8"
            elif path == "/state":
                payload, kind = snapshot.json_bytes(), "application/json"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: object) -> None:
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


async def read_tool(client, name: str) -> dict:
    if name not in {"get_game_state", "get_board_map"}:
        raise ValueError("Spectator can only call read tools.")
    result = await client.call_tool(name, {})
    if result.is_error or not isinstance(result.structured_content, dict):
        raise RuntimeError(f"MCP read failed: {name}")
    return result.structured_content


async def refresh_snapshot(client, snapshot: Snapshot, board: BoardMap | None,
                           game_id: str | None) -> tuple[BoardMap, str]:
    observation = GameObservation.model_validate(await read_tool(client, "get_game_state"))
    if board is None or game_id != observation.game_id:
        board = BoardMap.model_validate(await read_tool(client, "get_board_map"))
    if board.width < 1 or board.height < 1:
        raise ValueError("Invalid board dimensions.")
    snapshot.publish(board, observation)
    return board, observation.game_id


async def follow_game(connect, snapshot: Snapshot, interval: float) -> None:
    while True:
        try:
            async with connect() as client:
                board, game_id = None, None
                while True:
                    board, game_id = await asyncio.wait_for(
                        refresh_snapshot(client, snapshot, board, game_id), timeout=10
                    )
                    await asyncio.sleep(interval)
        except asyncio.CancelledError:
            raise
        except Exception:
            snapshot.disconnect()
            await asyncio.sleep(1)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--interval", type=float, default=0.5)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or not 0.1 <= args.interval <= 10:
        parser.error("Use a valid port and a polling interval from 0.1 to 10 seconds.")

    from mcp import Client
    from gamefoundry.settings import settings

    snapshot = Snapshot()
    server = make_server(snapshot, args.port)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    print(f"Live spectator: http://127.0.0.1:{args.port}", flush=True)
    try:
        asyncio.run(follow_game(
            lambda: Client(str(settings.mcp_server_url)), snapshot, args.interval
        ))
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


if __name__ == "__main__":
    main()
