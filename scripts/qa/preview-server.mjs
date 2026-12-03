import { once } from 'node:events';
import { createReadStream, existsSync, readFileSync, realpathSync, statSync } from 'node:fs';
import { createServer } from 'node:http';
import { extname, join, resolve } from 'node:path';
import { decodeStaticRequestPath, isPathInsideRoot } from '../utils/static-path.mjs';

const imageTypes = {
  '.png': 'image/png',
  '.webp': 'image/webp',
  '.svg': 'image/svg+xml',
};
const homepageTypes = {
  ...imageTypes,
  '.html': 'text/html',
  '.css': 'text/css',
  '.js': 'application/javascript',
  '.mjs': 'application/javascript',
  '.json': 'application/json',
  '.ico': 'image/x-icon',
};
const captureTypes = {
  ...imageTypes,
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.mjs': 'application/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.jpg': 'image/jpeg',
  '.woff2': 'font/woff2',
};

function isPublicFile(root, file) {
  return isPathInsideRoot(root, file) && isPathInsideRoot(realpathSync(root), realpathSync(file));
}

// These audits load the homepage for missing assets and keep extensions case-sensitive.
export function createHomepagePreviewServer() {
  const root = resolve('dist');
  return createServer((req, res) => {
    const pathname = req.url.split('?')[0];
    let file = join(root, pathname === '/' ? 'index.html' : pathname);
    try {
      if (isPathInsideRoot(root, file) && !existsSync(file)) file = join(root, 'index.html');
      if (isPublicFile(root, file)) {
        const data = readFileSync(file);
        res.writeHead(200, {
          'Content-Type': homepageTypes[extname(file)] || 'application/octet-stream',
        });
        res.end(data);
        return;
      }
    } catch {
      // Unreadable files and directories return the original plain 404.
    }
    res.writeHead(404);
    res.end('Not Found');
  });
}

function createDirectoryPreviewServer(mimeTypes, decodePath) {
  const root = resolve('dist');
  return createServer((req, res) => {
    const rawPath = req.url.split('?')[0];
    const pathname = decodePath ? decodeStaticRequestPath(rawPath) : rawPath;
    if (pathname !== null) {
      let file = join(root, pathname || '/');
      try {
        if (isPublicFile(root, file) && statSync(file).isDirectory())
          file = join(file, 'index.html');
        if (isPublicFile(root, file) && statSync(file).isFile()) {
          const mime = mimeTypes[extname(file).toLowerCase()] || 'application/octet-stream';
          res.writeHead(200, { 'Content-Type': mime });
          createReadStream(file)
            .on('error', () => res.destroy())
            .pipe(res);
          return;
        }
      } catch {
        // A missing directory index is also a 404.
      }
    }
    res.writeHead(404, { 'Content-Type': 'text/plain' });
    res.end('Not found');
  });
}

export function createCapturePreviewServer() {
  return createDirectoryPreviewServer(captureTypes, true);
}

export async function startDesignPreviewServer(port) {
  const server = createDirectoryPreviewServer(
    {
      ...captureTypes,
      '.jpeg': 'image/jpeg',
      '.ico': 'image/x-icon',
      '.woff': 'font/woff',
      '.ttf': 'font/ttf',
    },
    false
  );
  await once(server.listen(port, '127.0.0.1'), 'listening');
  return server;
}
