import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import express from 'express';
import type { Request, Response } from 'express';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const PORT = Number(process.env.PORT) || 3000;
const HOST = '0.0.0.0';

const WEB_LOGIN_DIR = path.join(__dirname, 'web-secure-login');
const APK_PATH = path.join(__dirname, 'static', 'a3mely-companion.apk');

const app = express();

app.use((_req, res, next) => {
  res.setHeader('X-Frame-Options', 'DENY');
  res.setHeader('X-Content-Type-Options', 'nosniff');
  res.setHeader('Referrer-Policy', 'no-referrer');
  res.setHeader('Cross-Origin-Opener-Policy', 'same-origin-allow-popups');
  res.setHeader(
    'Content-Security-Policy',
    "default-src 'self'; img-src 'self' data: https:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://accounts.google.com https://cdn.jsdelivr.net; font-src https://fonts.gstatic.com https://cdn.jsdelivr.net data:; script-src 'self' 'unsafe-inline' https://accounts.google.com https://cdn.jsdelivr.net; frame-src 'self' https://accounts.google.com; connect-src 'self' https://accounts.google.com https://zatona-503dc49d-default-rtdb.firebaseio.com; frame-ancestors 'none'; base-uri 'none'; form-action 'none';"
  );
  next();
});

app.get('/health', (_req: Request, res: Response) => {
  res.json({ status: 'running', service: 'A3MELY' });
});

app.get('/download/a3mely-companion.apk', (_req: Request, res: Response) => {
  if (fs.existsSync(APK_PATH)) {
    res.setHeader('Content-Type', 'application/vnd.android.package-archive');
    res.download(APK_PATH, 'A3MELY-Companion.apk');
    return;
  }
  res.status(404).send('APK is currently unavailable.');
});

app.use('/secure-login', express.static(WEB_LOGIN_DIR));
app.use(express.static(WEB_LOGIN_DIR));

app.get('/', (_req: Request, res: Response) => {
  res.sendFile(path.join(WEB_LOGIN_DIR, 'index.html'));
});

app.listen(PORT, HOST, () => {
  console.log(`A3MELY preview server listening on http://${HOST}:${PORT}`);
});
