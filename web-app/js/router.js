// Lightweight History API Client-Side Router for A3MELY Web App.
// Routes: /, /c/:threadId, /settings, /settings/devices, /study, /s/:shareId (plus legacy ?share=).

const BRAND_TITLE = 'A3MELY';
const HOME_TITLE = 'A3MELY | اعملي';

export function parseRoute(pathname = window.location.pathname, search = window.location.search) {
  const cleanPath = String(pathname || '/').replace(/\/+$/, '') || '/';
  const params = new URLSearchParams(search || '');
  const legacyShare = (params.get('share') || '').trim();
  if (legacyShare) {
    return { name: 'share', shareId: legacyShare };
  }

  const shareMatch = cleanPath.match(/^\/s\/([^/]+)$/);
  if (shareMatch) {
    return { name: 'share', shareId: decodeURIComponent(shareMatch[1]) };
  }

  const chatMatch = cleanPath.match(/^\/c\/([^/]+)$/);
  if (chatMatch) {
    return { name: 'chat', threadId: decodeURIComponent(chatMatch[1]) };
  }

  if (cleanPath === '/settings/devices') {
    return { name: 'settings', tab: 'devices' };
  }
  if (cleanPath === '/settings' || cleanPath.startsWith('/settings/')) {
    return { name: 'settings', tab: 'general' };
  }
  if (cleanPath === '/study') {
    return { name: 'study' };
  }

  return { name: 'home' };
}

export function buildPath(route) {
  if (!route || typeof route === 'string') {
    return String(route || '/') || '/';
  }
  if (route.name === 'chat' && route.threadId) {
    return `/c/${encodeURIComponent(String(route.threadId))}`;
  }
  if (route.name === 'settings') {
    return route.tab === 'devices' ? '/settings/devices' : '/settings';
  }
  if (route.name === 'study') {
    return '/study';
  }
  if (route.name === 'share' && route.shareId) {
    return `/s/${encodeURIComponent(String(route.shareId))}`;
  }
  return '/';
}

export function updateDocumentTitle(route, extraTitle = '') {
  const cleanExtra = String(extraTitle || '').trim();
  let nextTitle = HOME_TITLE;
  if (route?.name === 'chat') {
    nextTitle = cleanExtra ? `${cleanExtra} — ${BRAND_TITLE}` : HOME_TITLE;
  } else if (route?.name === 'settings') {
    nextTitle = route.tab === 'devices' ? `الأجهزة — ${BRAND_TITLE}` : `الإعدادات — ${BRAND_TITLE}`;
  } else if (route?.name === 'study') {
    nextTitle = `غرفة المذاكرة — ${BRAND_TITLE}`;
  } else if (route?.name === 'share') {
    nextTitle = cleanExtra ? `${cleanExtra} — ${BRAND_TITLE}` : `محادثة مشتركة — ${BRAND_TITLE}`;
  }
  document.title = nextTitle;
}

export function navigateTo(pathOrRoute, { replace = false, title = '' } = {}) {
  const targetPath = typeof pathOrRoute === 'string' ? (pathOrRoute || '/') : buildPath(pathOrRoute);
  const route = typeof pathOrRoute === 'string' ? parseRoute(targetPath, '') : pathOrRoute;
  const currentFull = `${window.location.pathname}${window.location.search}`;
  try {
    if (currentFull !== targetPath) {
      if (replace) {
        window.history.replaceState({ path: targetPath }, '', targetPath);
      } else {
        window.history.pushState({ path: targetPath }, '', targetPath);
      }
    }
  } catch (_) {}
  updateDocumentTitle(route, title);
  return route;
}

let _popHandler = null;

export function initRouter(onRouteChange) {
  if (_popHandler) {
    window.removeEventListener('popstate', _popHandler);
  }
  _popHandler = () => {
    const route = parseRoute();
    updateDocumentTitle(route);
    if (typeof onRouteChange === 'function') {
      onRouteChange(route);
    }
  };
  window.addEventListener('popstate', _popHandler);
}
