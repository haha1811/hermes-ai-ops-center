(() => {
  const SUPPORTED_STATES = ['working', 'blocked', 'celebrating', 'meeting', 'ready', 'offline', 'idle'];
  const roleAliases = (role) => {
    const raw = String(role || '').toLowerCase();
    return Array.from(new Set([raw, raw.replaceAll('_', '-'), raw.replaceAll('-', '_')]));
  };
  const normalize = (value) => String(value || '').toLowerCase().replace(/\.[^.]+$/, '').replace(/_/g, '-');
  const catalogUrl = '/api/assets';
  let catalog = null;
  const SCENE_MODES = new Set(['fallback', 'hybrid', 'cinematic']);
  const sceneLoadState = new Map();

  function setSceneMode(stage, mode, reason = '') {
    const safeMode = SCENE_MODES.has(mode) ? mode : 'fallback';
    if (stage.dataset.sceneMode !== safeMode) stage.dataset.sceneMode = safeMode;
    if (stage.dataset.sceneModeReason !== reason) stage.dataset.sceneModeReason = reason;
    stage.classList.toggle('scene-mode-fallback', safeMode === 'fallback');
    stage.classList.toggle('scene-mode-hybrid', safeMode === 'hybrid');
    stage.classList.toggle('scene-mode-cinematic', safeMode === 'cinematic');
  }

  function isSafeAssetUrl(url) {
    return typeof url === 'string' && url.startsWith('/assets/') && !url.includes('..') && !url.includes('\\');
  }

  function validateImage(asset, onReady, onFail) {
    if (!asset || !isSafeAssetUrl(asset.url)) {
      onFail('missing-or-unsafe-asset');
      return;
    }
    const cached = sceneLoadState.get(asset.url);
    if (cached === 'loaded') {
      onReady();
      return;
    }
    if (cached === 'failed') {
      onFail('asset-load-failed');
      return;
    }
    sceneLoadState.set(asset.url, 'loading');
    const img = new Image();
    img.decoding = 'async';
    img.onload = () => {
      sceneLoadState.set(asset.url, 'loaded');
      onReady();
    };
    img.onerror = () => {
      sceneLoadState.set(asset.url, 'failed');
      onFail('asset-load-failed');
    };
    img.src = asset.url;
  }


  function assets(category) {
    return (catalog && catalog.categories && catalog.categories[category]) || [];
  }

  function scoreExt(item) {
    const ext = String(item.ext || '').toLowerCase();
    return {'.svg': 4, '.png': 3, '.webp': 2, '.gif': 1, '.jpg': 0, '.jpeg': 0}[ext] ?? 0;
  }

  function pick(category, predicates) {
    const found = assets(category)
      .filter(item => predicates.some(fn => fn(item, normalize(item.stem || item.name))))
      .sort((a, b) => scoreExt(b) - scoreExt(a));
    return found[0] || null;
  }

  function stateForActor(el) {
    for (const s of SUPPORTED_STATES) if (el.classList.contains(s)) return s;
    return 'idle';
  }

  function agentAsset(role, state) {
    const aliases = roleAliases(role);
    const wanted = [];
    for (const alias of aliases) {
      wanted.push(`agent-${alias}-${state}`);
      wanted.push(`${alias}-${state}`);
    }
    for (const alias of aliases) {
      wanted.push(`agent-${alias}-idle`);
      wanted.push(`${alias}-idle`);
    }
    return pick('agents', wanted.map(key => (_item, stem) => stem === normalize(key)));
  }

  function sceneAsset(sceneId, layer) {
    const id = normalize(sceneId || 'office');
    return pick('scenes', [
      (_item, stem) => stem === `scene-${id}-${layer}`,
      (_item, stem) => stem === `${id}-${layer}`,
    ]);
  }

  function effectAsset(state) {
    const s = normalize(state || 'idle');
    return pick('effects', [
      (_item, stem) => stem === `effect-${s}`,
      (_item, stem) => stem.startsWith(`effect-${s}-`),
    ]);
  }

  function hologramAsset(target) {
    const t = normalize(target);
    return pick('hologram', [
      (_item, stem) => stem === `hologram-${t}`,
      (_item, stem) => stem.startsWith(`hologram-${t}-`),
    ]);
  }

  function currentSceneId() {
    const active = document.querySelector('[data-scene-btn].active');
    return active?.dataset?.sceneBtn || localStorage.getItem('team-dashboard-scene') || 'office';
  }

  function applyAgentAssets() {
    document.querySelectorAll('.actor[data-role]').forEach(actor => {
      const role = actor.dataset.role;
      const state = stateForActor(actor);
      const asset = agentAsset(role, state);
      const sprite = actor.querySelector('.sprite');
      if (sprite) {
        if (asset) {
          if (sprite.dataset.assetUrl !== asset.url) {
            sprite.dataset.assetUrl = asset.url;
            sprite.classList.add('asset-sprite');
            sprite.innerHTML = `<img src="${asset.url}" alt="${role} ${state}" loading="lazy" decoding="async">`;
          }
        } else if (sprite.dataset.assetUrl) {
          sprite.dataset.assetUrl = '';
          sprite.classList.remove('asset-sprite');
        }
      }
      const fx = effectAsset(state);
      let fxEl = actor.querySelector('.asset-effect');
      if (fx) {
        if (!fxEl) {
          fxEl = document.createElement('img');
          fxEl.className = 'asset-effect';
          fxEl.alt = '';
          fxEl.loading = 'lazy';
          fxEl.decoding = 'async';
          actor.querySelector('.sprite-wrap')?.appendChild(fxEl);
        }
        if (fxEl.src !== new URL(fx.url, location.origin).href) fxEl.src = fx.url;
      } else if (fxEl) {
        fxEl.remove();
      }
    });
  }

  function applySceneAssets() {
    const stage = document.getElementById('sceneStage');
    if (!stage) return;
    const id = currentSceneId();
    const bg = sceneAsset(id, 'background');
    const fg = sceneAsset(id, 'foreground');
    setSceneMode(stage, 'fallback', bg ? 'verifying-background-asset' : 'no-background-asset');
    if (bg && isSafeAssetUrl(bg.url)) {
      validateImage(
        bg,
        () => {
          stage.style.setProperty('--asset-scene-bg', `url("${bg.url}")`);
          stage.dataset.sceneAsset = bg.url;
          stage.classList.add('has-asset-scene-bg');
          setSceneMode(stage, 'cinematic', 'background-asset-loaded');
        },
        (reason) => {
          stage.style.removeProperty('--asset-scene-bg');
          stage.dataset.sceneAsset = '';
          stage.classList.remove('has-asset-scene-bg');
          setSceneMode(stage, 'fallback', reason);
        },
      );
    } else {
      stage.style.removeProperty('--asset-scene-bg');
      stage.dataset.sceneAsset = '';
      stage.classList.remove('has-asset-scene-bg');
    }
    let fgEl = stage.querySelector('.asset-scene-foreground');
    if (fg && isSafeAssetUrl(fg.url)) {
      if (!fgEl) {
        fgEl = document.createElement('img');
        fgEl.className = 'asset-scene-foreground effects-layer';
        fgEl.alt = '';
        fgEl.loading = 'lazy';
        fgEl.decoding = 'async';
        stage.appendChild(fgEl);
      }
      if (fgEl.src !== new URL(fg.url, location.origin).href) fgEl.src = fg.url;
    } else if (fgEl) {
      fgEl.remove();
    }
  }

  function applyHologramAssets() {
    const ring = hologramAsset('capacity-ring') || hologramAsset('capacity');
    const dome = hologramAsset('capacity-dome') || hologramAsset('dome');
    const holo = document.querySelector('.capacity-holo');
    const domeEl = document.querySelector('.hologram-dome');
    if (holo && ring) {
      holo.style.setProperty('--asset-holo-ring', `url("${ring.url}")`);
      holo.classList.add('has-asset-holo-ring');
    }
    if (domeEl && dome) {
      domeEl.style.setProperty('--asset-holo-dome', `url("${dome.url}")`);
      domeEl.classList.add('has-asset-holo-dome');
    }
  }

  function applyAll() {
    if (!catalog) return;
    applySceneAssets();
    applyAgentAssets();
    applyHologramAssets();
    document.dispatchEvent(new CustomEvent('hermes-team-assets-applied', { detail: catalog }));
  }

  async function refreshCatalog() {
    try {
      const res = await fetch(catalogUrl, { cache: 'no-store' });
      if (!res.ok) throw new Error(`asset catalog HTTP ${res.status}`);
      catalog = await res.json();
      window.HermesTeamAssets = { catalog, refresh: refreshCatalog, apply: applyAll };
      applyAll();
    } catch (err) {
      console.warn('[HermesTeamAssets] catalog unavailable; using CSS/emoji fallback', err);
    }
  }

  const style = document.createElement('style');
  style.textContent = `
    .scene-stage.has-asset-scene-bg{background-image:linear-gradient(180deg,rgba(5,8,20,.18) 0%,rgba(5,8,20,.28) 46%,rgba(5,8,20,.56) 100%),var(--asset-scene-bg)!important;background-size:cover!important;background-position:center center!important;}
    .scene-stage[data-scene-mode="cinematic"]::before,.scene-stage[data-scene-mode="cinematic"]::after{display:none!important;}
    .scene-stage[data-scene-mode="cinematic"] .fallback-scene-prop,.scene-stage[data-scene-mode="cinematic"] .environment-layer.fallback-layer,.scene-stage[data-scene-mode="cinematic"] .props-layer.fallback-layer,.scene-stage[data-scene-mode="cinematic"] .scene-ambient.fallback-layer{display:none!important;}
    .scene-stage.has-asset-scene-bg.scene-outdoor{background-image:linear-gradient(180deg,rgba(5,8,20,.20) 0%,rgba(5,8,20,.34) 44%,rgba(5,8,20,.62) 100%),var(--asset-scene-bg)!important;background-position:center center!important;}
    .scene-stage.has-asset-scene-bg.scene-office{background-image:linear-gradient(180deg,rgba(5,8,20,.14) 0%,rgba(5,8,20,.26) 48%,rgba(5,8,20,.58) 100%),var(--asset-scene-bg)!important;background-position:center center!important;}
    .asset-scene-foreground{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;pointer-events:none;z-index:5;mix-blend-mode:normal;}
    .sprite.asset-sprite{background:transparent!important;border:0!important;box-shadow:none!important;overflow:visible;}
    .sprite.asset-sprite::before,.sprite.asset-sprite::after{display:none!important;}
    .sprite.asset-sprite img{width:118px;height:118px;object-fit:contain;image-rendering:auto;filter:drop-shadow(0 12px 12px rgba(0,0,0,.30));}
    .asset-effect{position:absolute;width:74px;height:74px;right:4px;top:4px;object-fit:contain;pointer-events:none;z-index:8;filter:drop-shadow(0 0 12px rgba(115,247,255,.42));}
    .capacity-holo.has-asset-holo-ring::after{background-image:var(--asset-holo-ring)!important;background-size:contain!important;background-repeat:no-repeat!important;background-position:center!important;opacity:.9;}
    .hologram-dome.has-asset-holo-dome{background-image:var(--asset-holo-dome)!important;background-size:contain!important;background-repeat:no-repeat!important;background-position:center!important;border-color:transparent!important;}
  `;
  document.head.appendChild(style);

  const observer = new MutationObserver(() => requestAnimationFrame(applyAll));
  observer.observe(document.documentElement, { childList: true, subtree: true, attributes: true, attributeFilter: ['class', 'style'] });
  refreshCatalog();
  setInterval(refreshCatalog, 5000);
})();
