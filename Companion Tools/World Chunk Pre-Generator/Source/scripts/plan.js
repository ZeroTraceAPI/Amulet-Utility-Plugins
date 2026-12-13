export const AREA = "zerotraceapi_wcp_persistence_diagnostic";
export const SPEEDS = Object.freeze([
    {name:"Very slow",width:2,perTick:1,pause:10,budgetMs:2},
    {name:"Slow",width:4,perTick:1,pause:5,budgetMs:3},
    {name:"Balanced",width:8,perTick:8,pause:2,budgetMs:4},
    {name:"Fast",width:12,perTick:48,pause:2,budgetMs:8},
    {name:"Very fast",width:16,perTick:128,pause:2,budgetMs:12}
].map(Object.freeze));
const LIMIT = 29999984;
export const MAX_RADIUS = 20000;
export const MAX_CUSTOM_WORK = 4096;
export const MAX_CUSTOM_SIDE = 64;
export const MAX_CUSTOM_BUDGET = 50;
// The player's containing chunk is the center, including at negative coordinates.
export function playerCenter(location) {
    const x = Math.floor(location.x / 16);
    const z = Math.floor(location.z / 16);
    if (!Number.isSafeInteger(x) || !Number.isSafeInteger(z)) throw new Error("Player location unavailable.");
    return {x, z};
}
function whole(value, min, max, label) {
    if (typeof value === "string") {
        if (!/^-?\d+$/.test(value.trim())) throw new Error(`${label}: enter a whole number.`);
        value = Number(value);
    }
    if (!Number.isSafeInteger(value) || value < min || value > max) throw new Error(`${label}: enter ${min} to ${max}.`);
    return value;
}
export function plan(x, z, radius, capacity, speed = 2, batchMode = 0) {
    x = whole(x, -1874999, 1874999, "Center chunk X");
    z = whole(z, -1874999, 1874999, "Center chunk Z");
    radius = whole(radius, 0, MAX_RADIUS, "Chunk radius");
    speed = whole(speed, 0, SPEEDS.length-1, "Speed");
    batchMode = whole(batchMode, 0, 2, "Batch size");
    const preset = SPEEDS[speed];
    const side = 2 * radius + 1;
    const widthLimit = batchMode === 0 ? preset.width : Math.min(preset.width, batchMode === 1 ? 8 : 4);
    let width = Math.min(widthLimit, side, Math.floor(Math.sqrt(capacity)));
    if (!Number.isFinite(width) || width < 1) throw new Error("Insufficient temporary ticking area capacity.");
    let depth = width;
    // Rectangular batches can cover the same region with fewer loading requests at higher speeds.
    if (speed >= 3 && batchMode === 0) {
        const limit = Math.min(preset.width, side);
        let bestCount = Math.ceil(side / width) ** 2;
        for (let w = 1; w <= limit; w++) {
            const d = Math.min(limit, Math.floor(capacity / w));
            if (d < 1) continue;
            const count = Math.ceil(side / w) * Math.ceil(side / d);
            if (count < bestCount || (count === bestCount && w * d > width * depth)) {
                width = w;
                depth = d;
                bestCount = count;
            }
        }
    }
    for (const c of [x, z]) {
        if ((c - radius) * 16 < -LIMIT || (c + radius + 1) * 16 - 1 > LIMIT) throw new Error("Region exceeds supported world coordinates.");
    }
    return {x, z, radius, width, depth, speed, batchMode, perTick:preset.perTick, pause:preset.pause, budgetMs:preset.budgetMs, total:side*side};
}
// Custom tuning uses center-outward traversal and explicit bounded work settings.
export function customPlan(x,z,radius,capacity,settings) {
    const base=plan(x,z,radius,capacity,4,2);
    const side=2*base.radius+1;
    const width=Math.min(side,whole(settings.width,1,MAX_CUSTOM_SIDE,"Batch width"));
    const depth=Math.min(side,whole(settings.depth,1,MAX_CUSTOM_SIDE,"Batch depth"));
    if(width*depth>capacity) throw new Error(`Batch requires ${width*depth} chunks; only ${capacity} are available. Choose smaller dimensions.`);
    return {...base,width,depth,custom:true,perTick:whole(settings.perTick,1,MAX_CUSTOM_WORK,"Chunks per tick"),
        pause:whole(settings.pause,1,20,"Loading pause"),budgetMs:whole(settings.budgetMs,1,MAX_CUSTOM_BUDGET,"Work budget")};
}
// The geometry search minimizes loading requests for the entire square and favors compact rectangles on ties.
// Search is bounded by the custom dimension limit, independent of the requested radius.
export function optimalGeometry(side,capacity) {
    side=whole(side,1,2*MAX_RADIUS+1,"Region width");
    capacity=whole(capacity,1,Number.MAX_SAFE_INTEGER,"Available ticking chunks");
    const limit=Math.min(side,MAX_CUSTOM_SIDE,capacity);
    let best;
    for(let w=1;w<=limit;w++) {
        for(let d=w;d<=Math.min(limit,Math.floor(capacity/w));d++) {
            const count=Math.ceil(side/w)*Math.ceil(side/d);
            const moreCompact=best && d*best.width < best.depth*w;
            const equallyCompact=best && d*best.width === best.depth*w;
            if(!best || count<best.count || (count===best.count && (moreCompact || (equallyCompact && w*d>best.width*best.depth)))) {
                best={width:w,depth:d,count};
            }
        }
    }
    return best;
}
// A shorter final row can use wider batches without exceeding the available capacity.
// The fixed layout is retained unless the final-row adjustment reduces loading requests.
function boundaryGeometry(side,capacity,fixed=optimalGeometry(side,capacity)) {
    let best=fixed;
    const limit=Math.min(side,MAX_CUSTOM_SIDE,capacity);
    for(let depth=1;depth<=limit;depth++) {
        const width=Math.min(limit,Math.floor(capacity/depth));
        const tail=side%depth;
        if(!tail || Math.max(width/depth,depth/width)>2.5)continue;
        const edgeWidth=Math.min(limit,Math.floor(capacity/tail));
        if(Math.max(edgeWidth/tail,tail/edgeWidth)>2.5)continue;
        const count=Math.floor(side/depth)*Math.ceil(side/width)+Math.ceil(side/edgeWidth);
        if(count<best.count)best={width,depth,edgeWidth,count};
    }
    return best;
}
export function batchCount(p) {
    const side=2*p.radius+1;
    return p.batchCount??Math.ceil(side/p.width)*Math.ceil(side/p.depth);
}
// Automatic selection uses center-outward loading with a pause between areas.
export function optimizedPlan(x,z,radius,capacity,fixed=false) {
    radius=whole(radius,0,MAX_RADIUS,"Chunk radius");
    const side=2*radius+1;
    const geometry=optimalGeometry(side,capacity);
    const selected=fixed?geometry:boundaryGeometry(side,capacity,geometry);
    const edgeDepth=side%selected.depth;
    const work=Math.max(selected.width*selected.depth,(selected.edgeWidth??0)*edgeDepth);
    return {...customPlan(x,z,radius,capacity,{...selected,pause:1,perTick:work,budgetMs:50}),optimized:true,
        edgeWidth:selected.edgeWidth,batchCount:selected.count,fixed};
}
// Rectangular batches are visited in rings around the player's starting batch.
// Ring traversal requires no array of tiles, even at maximum radius.
export function* batches(p, dimension) {
    const side=2*p.radius+1;
    const nx=Math.ceil(side/p.width),nz=Math.ceil(side/p.depth);
    const cx=Math.floor(p.radius/p.width),cz=Math.floor(p.radius/p.depth);
    function rowWidth(j) { return p.edgeWidth && j===nz-1?p.edgeWidth:p.width; }
    function* indices() {
        if(p.edgeWidth) {
            // Each row has its own column grid. Rings are measured from the column containing the player in that row.
            const rowBounds=j=>{const w=rowWidth(j),c=Math.floor(p.radius/w);return {c,l:-c,h:Math.ceil(side/w)-1-c};};
            const regular=rowBounds(0),edge=rowBounds(nz-1);
            const max=Math.max(cz,nz-1-cz,-regular.l,regular.h,-edge.l,edge.h);
            function* horizontal(j,l,h,reverse=false) {
                if(j<0||j>=nz)return;
                const b=rowBounds(j),lo=Math.max(l,b.l),hi=Math.min(h,b.h);
                if(reverse){for(let i=hi;i>=lo;i--)yield [i+b.c,j];}
                else {for(let i=lo;i<=hi;i++)yield [i+b.c,j];}
            }
            yield [rowBounds(cz).c,cz];
            for(let r=1;r<=max;r++) {
                yield* horizontal(cz-r,-r,r);
                for(let j=Math.max(0,cz-r+1);j<=Math.min(nz-1,cz+r);j++)yield* horizontal(j,r,r);
                yield* horizontal(cz+r,-r,r-1,true);
                for(let j=Math.min(nz-1,cz+r-1);j>=Math.max(0,cz-r+1);j--)yield* horizontal(j,-r,-r);
            }
            return;
        }
        yield [cx,cz];
        const max=Math.max(cx,cz,nx-1-cx,nz-1-cz);
        for(let r=1;r<=max;r++) {
            const l=cx-r,h=cx+r,t=cz-r,b=cz+r;
            if(t>=0)for(let i=Math.max(0,l);i<=Math.min(nx-1,h);i++)yield [i,t];
            if(h<nx)for(let j=Math.max(0,t+1);j<=Math.min(nz-1,b);j++)yield [h,j];
            if(b<nz)for(let i=Math.min(nx-1,h-1);i>=Math.max(0,l);i--)yield [i,b];
            if(l>=0)for(let j=Math.min(nz-1,b-1);j>=Math.max(0,t+1);j--)yield [l,j];
        }
    }
    for(const [i,j] of indices()) {
        const width=rowWidth(j);
        const x=p.x-p.radius+i*width,z=p.z-p.radius+j*p.depth;
        const ex=Math.min(x+width-1,p.x+p.radius),ez=Math.min(z+p.depth-1,p.z+p.radius);
        yield {x,z,ex,ez,count:(ex-x+1)*(ez-z+1),options:{dimension,
            from:{x:x*16,y:dimension.heightRange.min,z:z*16},
            to:{x:(ex+1)*16-1,y:dimension.heightRange.max-1,z:(ez+1)*16-1}}};
    }
}
