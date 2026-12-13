// Glass is temporarily placed only in empty air at the upper world boundary, with clear space around and below it.
// Both writes happen together without yielding; the original air permutation is restored.
export function pulseAir(dimension, x, z, temporary, offsetX=8, offsetZ=8) {
    const y=dimension.heightRange.max-1;
    const pos={x:x*16+offsetX,y,z:z*16+offsetZ};
    for (let dy=-1;dy<=0;dy++) for(let dz=-1;dz<=1;dz++) for(let dx=-1;dx<=1;dx++) {
        const block=dimension.getBlock({x:pos.x+dx,y:y+dy,z:pos.z+dz});
        if (block?.typeId !== "minecraft:air") return false;
    }
    const block=dimension.getBlock(pos);
    if (block?.typeId !== "minecraft:air") return false;
    const original=block.permutation;
    try {
        block.setPermutation(temporary);
        if (block.typeId !== "minecraft:glass") throw new Error("Temporary block placement was not confirmed.");
    } finally {
        // A failed write is not allowed to replace an unexpected block.
        try {
            const current=dimension.getBlock(pos);
            if (current?.typeId === "minecraft:glass") current.setPermutation(original);
            if (dimension.getBlock(pos)?.typeId !== "minecraft:air") throw new Error("Expected air.");
        } catch (error) {
            throw new Error(`Air restoration failed at ${pos.x} ${pos.y} ${pos.z}. Inspect this location before continuing. ${String(error)}`);
        }
    }
    return true;
}

// Alternative positions remain inside the same chunk, including their surrounding air checks.
// An unsuccessful air check never changes a block; a write or restoration error is not retried.
export function pulseChunk(dimension,x,z,temporary) {
    if(pulseAir(dimension,x,z,temporary))return true;
    for(let dz=1;dz<=14;dz++)for(let dx=1;dx<=14;dx++) {
        if(dx===8&&dz===8)continue;
        if(pulseAir(dimension,x,z,temporary,dx,dz))return true;
    }
    return false;
}
