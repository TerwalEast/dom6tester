"use strict";

// One fixed sky for the two headers and the edges of the battlefield. Only
// the brief chart reveal needs a frame loop. The sky itself never rotates.
const NightSky = (() => {
  const get = name => document.getElementById(name);
  const night = get("night"), backdrop = get("map-night");
  const centre = document.querySelector(".sky-center");
  const mini = get("stellar-map"), veil = get("map-veil"), caption = get("sky-caption");
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  const clamp = n => Math.max(0, Math.min(1, n));
  const smooth = t => t * t * (3 - 2 * t);
  function surface(w, h) {
    const c = document.createElement("canvas");
    c.width = w;
    c.height = h;
    return c;
  }

  // Seeded, layered clouds give the band of stars a broken, dusty edge.
  let seed = 1947;
  function random() {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed / 4294967296;
  }
  const lattice = Float32Array.from({length:65536}, random);
  function noise(x, y) {
    const i = Math.floor(x), j = Math.floor(y), u = smooth(x-i), v = smooth(y-j);
    const p = (i + 256*j) & 65535;
    return (lattice[p]*(1-u) + lattice[(p+1)&65535]*u)*(1-v) +
           (lattice[(p+256)&65535]*(1-u) + lattice[(p+257)&65535]*u)*v;
  }
  function clouds(x, y) {
    let value = 0;
    for (let weight = .5; weight > .01; weight *= .53) {
      value += noise(x, y) * weight;
      [x, y] = [1.62*x - 1.27*y + 15, 1.27*x + 1.62*y];
    }
    return value;
  }
  function glint(ctx, x, y, size, color) {
    ctx.save();
    ctx.translate(x,y);
    ctx.scale(size,size);
    const halo = ctx.createRadialGradient(0,0,0,0,0,3);
    halo.addColorStop(0, color);
    halo.addColorStop(.18, color+"65");
    halo.addColorStop(.48, color+"19");
    halo.addColorStop(1, color+"00");
    ctx.fillStyle = halo;
    ctx.fillRect(-3,-3,6,6);
    ctx.fillStyle = "#fffae1";
    ctx.beginPath();
    ctx.moveTo(0,-1.45);
    ctx.bezierCurveTo(.08,-.14,.16,-.08,1.18,0);
    ctx.bezierCurveTo(.16,.08,.08,.14,0,1.45);
    ctx.bezierCurveTo(-.08,.14,-.16,.08,-1.18,0);
    ctx.bezierCurveTo(-.16,-.08,-.08,-.14,0,-1.45);
    ctx.fill();
    ctx.restore();
  }

  function paintSky() {
    const mist = surface(900,300), brush = mist.getContext("2d");
    const rgba = brush.createImageData(mist.width,mist.height);
    const band = (x,y) => y - .86 + .73*x + .095*Math.sin(x*8);
    for (let j = 0; j < mist.height; j++) {
      const y = j / mist.height;
      for (let i = 0; i < mist.width; i++) {
        const x = i / mist.width, k = (j*mist.width+i)*4;
        const n = clouds(10*x, 4*y), dust = clouds(26*x + 9*n, 9*y);
        const dy = band(x,y) + .34*(n-.5);
        const lane = 1 - .77*Math.exp(-190*(dy-.32*(dust-.52))**2);
        const glow = Math.exp(-12*dy*dy) * (.28 + 3.25*n*n) * lane;
        const gold = Math.pow(clamp(1.85*dust-.52),2)*glow;
        const blue = (.42 + .8*dust)*glow;
        const shade = 1 - .54*Math.exp(-38*(x-.5)**2);
        rgba.data[k]   = 4 + shade*(4*n + 8*blue + 62*gold);
        rgba.data[k+1] = 9 + shade*(11*n + 29*blue + 40*gold);
        rgba.data[k+2] = 11 + shade*(14*n + 36*blue + 16*gold);
        rgba.data[k+3] = 255;
      }
    }
    brush.putImageData(rgba,0,0);
    const sky = surface(2880,960), ctx = sky.getContext("2d");
    ctx.scale(2,2);
    ctx.drawImage(mist,0,0,1440,480);
    ctx.globalCompositeOperation = "lighter";
    for (let i = 0; i < 46000; i++) {
      const x = random(), y = random();
      const weight = Math.exp(-23*(band(x,y)+.2*(noise(x*13,y*6)-.5))**2);
      if (random() > weight + .09) continue;
      const size = .28 + 1.06*random()**8;
      const color = random() > .38 ? "#ffdc98" : "#b5e5ed";
      ctx.globalAlpha = (.1 + .56*random()**3) * (.55 + weight*.45);
      ctx.fillStyle = color;
      ctx.fillRect(x*1440,y*480,size,size);
    }
    for (let i = 0; i < 185; i++) {
      const x = random(), y = random();
      if (Math.abs(x-.5) < .14 && Math.abs(y-.5) < .26) continue;
      ctx.globalAlpha = .46 + .54*random();
      glint(ctx,x*1440,y*480,1+4.7*random()**4,random() > .32 ? "#ffd990" : "#a5dff3");
    }
    return sky;
  }
  const sky = paintSky();
  function resize(canvas, scale = 2) {
    const ratio = Math.min(window.devicePixelRatio || 1,scale);
    const w = Math.round(canvas.clientWidth*ratio), h = Math.round(canvas.clientHeight*ratio);
    if (canvas.width === w && canvas.height === h) return false;
    canvas.width = w;
    canvas.height = h;
    return w && h;
  }
  function cover(ctx) {
    const {width:w, height:h} = ctx.canvas;
    const scale = Math.max(w / sky.width, h / sky.height);
    const dx = sky.width * scale, dy = sky.height * scale;
    ctx.drawImage(sky,(w-dx)/2,(h-dy)/2,dx,dy);
  }

  // Sample the actual province mask once, at a bounded resolution. Physical
  // borders, coastlines and star positions all come from the active plane.
  function trace(map) {
    const scale = Math.min(1024/map.width,640/map.height,2);
    const w = Math.max(1,Math.round(map.width*scale)), h = Math.max(1,Math.round(map.height*scale));
    const layer = surface(w,h), ctx = layer.getContext("2d");
    const img = ctx.createImageData(w,h), data = img.data;
    const previous = new Uint16Array(w);
    // The preview must not trace borders between two unseen provinces.
    const terrain = ["wall", ...map.anchors.map(a=>a[2][0] === "unknown" ? "wall" : a[2][0])];
    const water = terrain.map(t=>t === "deep" || t === "sea");
    const land = terrain.map(t=>t !== "wall" && t !== "deep" && t !== "sea");
    const joins = new Set(), stride = terrain.length;
    const borderPixels = [];
    const margin = .21*Math.min(w,h);
    for (let y=0; y<h; y++) {
      const row = Math.floor((y+.5)*map.height/h)*map.width;
      let left;
      for (let x=0; x<w; x++) {
        const id = map.pixels[row+Math.floor((x+.5)*map.width/w)];
        const edge = x && left!==id ? left : y && previous[x]!==id ? previous[x] : null;
        const k = (y*w+x)*4;
        // Fade the straight outer crop into sky, while keeping all stars visible.
        const rim = Math.min(x,w-1-x,y,h-1-y)/margin;
        const grain = noise(x/35,y/35)*.22 + noise(x/11,y/11)*.1;
        const feather = smooth(clamp(rim + grain - .28));
        if (edge !== null && (terrain[id] !== "wall" || terrain[edge] !== "wall")) {
          const coast = land[edge] !== land[id];
          if (feather) borderPixels.push([x,y,coast,feather]);
          if (map.anchors.length < 80 && id && edge && terrain[id]!=="wall" && terrain[edge]!=="wall") {
            joins.add(Math.min(id,edge)*stride+Math.max(id,edge));
          }
        }
        if (land[id] || water[id]) {
          const tint = noise(x/86,y/86)*.44+grain;
          data[k] = land[id] ? 57+56*tint : 14;
          data[k+1] = land[id] ? 66+42*tint : 72+35*tint;
          data[k+2] = land[id] ? 51+26*tint : 89+52*tint;
          data[k+3] = (75 + 68*tint)*feather;
        }
        previous[x] = left = id;
      }
    }
    const radius = map.anchors.length < 60 ? 2 : 1;
    for (const [x,y,coast,opacity] of borderPixels) {
      for (let j=-radius; j<=radius; j++) {
        for (let i=-radius; i<=radius; i++) {
          if (x+i<0 || y+j<0 || x+i>=w || y+j>=h) continue;
          const k = ((y+j)*w+x+i)*4;
          const alpha = opacity * (coast ? 245 : 190) * (1 - .67*Math.hypot(i,j)/radius);
          if (alpha < data[k+3]) continue;
          data[k] = 255;
          data[k+1] = coast ? 229 : 197;
          data[k+2] = coast ? 167 : 123;
          data[k+3] = alpha;
        }
      }
    }
    ctx.putImageData(img,0,0);
    ctx.strokeStyle = "#ffdf92aa";
    ctx.lineWidth = 2;
    ctx.beginPath();
    for (const pair of joins) {
      const [a,b] = [Math.floor(pair/stride),pair%stride].map(id=>map.anchors[id-1]);
      if (!a || !b || Math.hypot(a[0]-b[0],a[1]-b[1]) > 2*Math.sqrt(map.width*map.height/map.anchors.length)) continue;
      ctx.moveTo((a[0]+.5)*w/map.width,(a[1]+.5)*h/map.height);
      ctx.lineTo((b[0]+.5)*w/map.width,(b[1]+.5)*h/map.height);
    }
    ctx.stroke();
    return layer;
  }

  const star = surface(72,72);
  glint(star.getContext("2d"),36,36,12,"#ffcd73");
  let map, atlas, focus, colors, pose, received, raf, start, preview = 0;
  let markers = new Map();
  function fitted(canvas, inset = 1) {
    const {width:w,height:h} = canvas;
    const scale = Math.min(w/map.width, h/map.height)*inset;
    return {scale, x:(w-map.width*scale)/2, y:(h-map.height*scale)/2};
  }
  function chart(ctx, position, progress) {
    const {x,y,scale} = position;
    const w = map.width*scale, h = map.height*scale;
    const small = ctx.canvas === mini;
    const density = Math.sqrt(w*h/map.anchors.length);
    const ratio = small ? Math.min(window.devicePixelRatio || 1,2) : 1;
    const size = Math.max(small ? 1.1*ratio : 1.8, Math.min(density*.11,small ? 6.5*ratio : 11));
    if (atlas) {
      ctx.imageSmoothingQuality = small ? "high" : "low";
      ctx.globalAlpha = smooth(clamp((progress-.09)*2.65));
      ctx.drawImage(atlas,x,y,w,h);
      ctx.globalAlpha = 1;
    }
    for (const [i,[ax,ay,types]] of map.anchors.entries()) {
      if (types[0] === "wall" || types[0] === "unknown") continue;
      const px = (ax+.5)*scale+x, py = (ay+.5)*scale+y;
      const distance = Math.hypot((ax+.5)/map.width-.5,(ay+.5)/map.height-.5);
      const light = clamp((progress - distance*.44 - (i%5)*.012)*7);
      if (!light) continue;
      const extent = size*(.76 + .12*(i%4) + 1.5*(1-light))*3;
      ctx.globalAlpha = light;
      ctx.drawImage(star,px-extent,py-extent,2*extent,2*extent);
      ctx.globalAlpha = 1;
      if (!small) continue;
      const number = map.first+i, sides = markers.get(number);
      if (number !== focus && !sides) continue;
      const r = Math.max(5.5*ratio,size*1.55);
      ctx.beginPath();
      ctx.moveTo(px,py-r);
      ctx.lineTo(px+r,py);
      ctx.lineTo(px,py+r);
      ctx.lineTo(px-r,py);
      ctx.closePath();
      ctx.lineWidth = 3*ratio;
      ctx.strokeStyle = "#071013c0";
      ctx.stroke();
      ctx.strokeStyle = sides?.length === 1 ? colors[sides[0]] : "#fff1ba";
      ctx.lineWidth = 1.55*ratio;
      ctx.stroke();
    }
  }
  function drawMini(progress = 1) {
    const ctx = mini.getContext("2d");
    ctx.clearRect(0,0,mini.width,mini.height);
    if (map && mini.width && mini.height) chart(ctx,fitted(mini,.94),progress);
  }

  // An irregular, feathered front clears the sky from the centre out.
  // A small alpha mask avoids touching the map's own pixel buffer on each frame.
  const mask = surface(192,108), maskCtx = mask.getContext("2d");
  const fade = maskCtx.createImageData(mask.width,mask.height);
  const delays = Float32Array.from({length:mask.width*mask.height},(_,i)=>{
    const x = i%mask.width/mask.width, y = Math.floor(i/mask.width)/mask.height;
    return Math.hypot(x-.5,y-.5)*.53 + noise(12*x,8*y)*.08 + noise(39*x,23*y)*.035;
  });
  function drawVeil(progress) {
    const ctx = veil.getContext("2d");
    if (backdrop.width && backdrop.height) ctx.drawImage(backdrop,0,0,veil.width,veil.height);
    else cover(ctx);
    chart(ctx, pose || fitted(veil), progress);
    if (progress < .4) return;
    for (let i = 0; i < delays.length; i++) {
      fade.data[i*4+3] = 255*smooth(clamp((progress - .4 - delays[i])/.22));
    }
    maskCtx.putImageData(fade,0,0);
    ctx.globalCompositeOperation = "destination-out";
    ctx.drawImage(mask,0,0,veil.width,veil.height);
    ctx.globalCompositeOperation = "source-over";
  }
  function finish() {
    cancelAnimationFrame(raf);
    raf = pose = null;
    veil.hidden = true;
    drawMini();
  }
  function frame(now) {
    const progress = (now-start)/1450;
    if (progress >= 1 || reduced.matches || document.hidden) return finish();
    drawMini(progress);
    drawVeil(progress);
    raf = requestAnimationFrame(frame);
  }
  function labelChart(label, busy) {
    caption.textContent = label;
    mini.parentElement.setAttribute("aria-busy",String(busy));
    get("viewport").setAttribute("aria-busy",String(busy));
  }
  function reset(label = "", busy = false) {
    map = atlas = focus = null;
    markers = new Map();
    preview = 0;
    finish();
    centre.classList.remove("charted");
    labelChart(label,busy);
  }
  function receive(header, fraction) {
    map = header;
    received = fraction;
    if (raf || reduced.matches || document.hidden) return;
    raf = requestAnimationFrame(()=>{
      raf = null;
      if (!map || atlas) return;
      veil.hidden = false;
      resize(veil,1);
      centre.classList.add("charted");
      preview = .10 + received*.29;
      drawMini(preview);
      drawVeil(preview);
    });
  }
  function reveal(plane, view, title) {
    cancelAnimationFrame(raf);
    map = plane;
    atlas = trace(map);
    centre.classList.add("charted");
    labelChart(title,false);
    resize(mini);
    if (reduced.matches || document.hidden) return finish();
    veil.hidden = false;
    resize(veil,1);
    if (!veil.width || !veil.height) return finish();
    pose = {...view};
    drawVeil(preview);
    start = performance.now() - preview*1450;
    raf = requestAnimationFrame(frame);
  }

  // Keep the marker colours in sync. Panning and flag image loads can
  // repaint the battlefield many times without changing the small chart.
  function mark(province, selected, palette, view) {
    const changed = focus !== province || markers.size !== selected.size ||
      [...selected].some(([id,sides]) => String(markers.get(id)) !== String(sides));
    focus = province;
    markers = selected;
    colors = palette;
    if (pose && (changed || view.x !== pose.x || view.y !== pose.y || view.scale !== pose.scale)) finish();
    else if (changed && atlas) drawMini();
  }
  const resizeSky = new ResizeObserver(entries=>{
    for (const {target} of entries) {
      if (target === mini) {
        if (resize(mini) && !raf) drawMini();
      } else if (resize(target,target === backdrop ? 1 : 2)) {
        cover(target.getContext("2d"));
        if (target === backdrop && pose &&
            (backdrop.width !== veil.width || backdrop.height !== veil.height)) finish();
      }
    }
  });
  for (const canvas of [night,backdrop,mini]) resizeSky.observe(canvas);
  get("viewport").addEventListener("pointerdown", ()=>{if (pose) finish();});
  document.addEventListener("visibilitychange",()=>{if (document.hidden && (raf || !veil.hidden)) finish();});
  reduced.addEventListener("change",()=>{if (reduced.matches && (raf || !veil.hidden)) finish();});
  return {reset, receive, reveal, mark};
})();
