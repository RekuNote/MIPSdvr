"""Transfer one workspace development tool into the disposable guest."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shlex
import threading
from guest_console import execute


def upload(console_port, source, destination, prepare=''):
    content = Path(source).read_bytes()

    class Download(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != '/artifact':
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Length', str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(('127.0.0.1', 0), Download) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            target = shlex.quote(destination)
            prefix = prepare + '; ' if prepare else ''
            result = execute(console_port, prefix + f'/bin/busybox timeout 10 /bin/busybox wget -q -O {target} '
                             f'http://10.0.2.2:{server.server_port}/artifact && '
                             f'/bin/busybox chmod 700 {target} && /bin/busybox wc -c {target}', 30)
            print(result[-800:])
            return result
        finally:
            server.shutdown()
            thread.join()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('console_port', type=int)
    parser.add_argument('source', type=Path)
    parser.add_argument('destination')
    args = parser.parse_args()
    upload(args.console_port, args.source, args.destination)
