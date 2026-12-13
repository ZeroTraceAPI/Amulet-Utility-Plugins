import {CommandPermissionLevel,CustomCommandStatus,PlayerPermissionLevel,BlockPermutation,ItemStack,InputButton,ButtonState,system,world} from "@minecraft/server";
import {ActionFormData,ModalFormData,FormCancelationReason} from "@minecraft/server-ui";
import {AREA,SPEEDS,MAX_RADIUS,MAX_CUSTOM_WORK,MAX_CUSTOM_SIDE,MAX_CUSTOM_BUDGET,plan,customPlan,optimizedPlan,batchCount,playerCenter} from "./plan.js";
import {release,run,createLoader} from "./run.js";
const BOOK_NAME="World Chunk Pre-Generator";
const BOOK_LORE=["Chunk generation menu", "Use or sneak while holding to open."];
const LEGACY_LORE=["Persistence diagnostic menu", "Use or sneak while holding to open."];
const PREFIX="[WCP] ";
let active;
let lastResult;
let loader;
function loadingManager() { return loader ??= createLoader(world.tickingAreaManager,system,text=>console.warn(PREFIX+text)); }
const menus=new Set();
const player=id=>world.getAllPlayers().find(p=>p.id===id);
const permitted=p=>p?.playerPermissionLevel===PlayerPermissionLevel.Operator;
function tell(id,text) { const p=player(id); if(p) p.sendMessage(PREFIX+text); else console.warn(PREFIX+text); }
function marked(item) { return item?.typeId==="minecraft:book" && item.nameTag===BOOK_NAME && [BOOK_LORE,LEGACY_LORE].some(lore=>JSON.stringify(item.getLore())===JSON.stringify(lore)); }
function hasMenuBook(container) {
    if(!container)return false;
    for(let i=0;i<container.size;i++) if(marked(container.getItem(i)))return true;
    return false;
}
function book(id,automatic=false) {
    const p=player(id);
    if(!permitted(p)) return;
    const c=p.getComponent("minecraft:inventory")?.container;
    if(!c) throw new Error("Inventory unavailable.");
    if(hasMenuBook(c)) {if(!automatic)tell(id,"You already have a menu book.");return;}
    if(c.emptySlotsCount<1) {tell(id,"Inventory full. Free a slot and use /wcp:book, or open /function wcp.");return;}
    const item=new ItemStack("minecraft:book",1);
    item.nameTag=BOOK_NAME;
    item.setLore(BOOK_LORE);
    if(c.addItem(item)) throw new Error("The book could not be added.");
    tell(id,"Menu book added. Hold it and press Sneak if Use does not open the menu.");
}
const BATCH_NAMES=["Automatic (based on speed)", "Up to 8 x 8 chunks", "Up to 4 x 4 chunks"];
const SPEED_NAMES=["Very slow - lowest workload", "Slow - reduced workload", "Balanced - recommended", "Fast - higher workload", "Very fast - highest workload"];
function capacityText(manager) {
    return `Ticking chunk capacity (this pack): ${manager.maxChunkCount} maximum / ${manager.chunkCount} used / ${manager.maxChunkCount-manager.chunkCount} available`;
}
function details(p,dimension) {
    const x1=(p.x-p.radius)*16, x2=(p.x+p.radius+1)*16-1;
    const z1=(p.z-p.radius)*16, z2=(p.z+p.radius+1)*16-1;
    return `Radius: ${p.radius} chunks in each direction\nTotal: ${p.total.toLocaleString("en-US")} chunks (${2*p.radius+1} x ${2*p.radius+1})\nSpeed: ${p.optimized?"Optimized":p.custom?"Custom":SPEEDS[p.speed].name}\nLoading strategy: Center outward\nBatch size: ${p.width} x ${p.depth} chunks${p.edgeWidth?` / final row up to ${p.edgeWidth} x ${(2*p.radius+1)%p.depth}`:""}\nLoading requests: ${batchCount(p)}\nLoading pause: ${p.pause} ${p.pause===1?"tick":"ticks"}\nWork limit: ${p.perTick} chunks / tick; ${p.budgetMs} ms budget\nCenter chunk: X ${p.x}, Z ${p.z}\nArea: X ${x1} to ${x2}, Z ${z1} to ${z2}\nDimension: ${dimension.id==="minecraft:overworld"?"Overworld":dimension.id}`;
}
function progress(job) {
    const p=job.plan;
    const totalBatches=batchCount(p);
    const loadingMs=(job.loadingMs??0)+(job.loadStarted===undefined?0:Math.max(0,Date.now()-job.loadStarted));
    const batch=job.batch;
    const location=batch?`\nCurrent / last batch: chunk X ${batch.x} to ${batch.ex}, Z ${batch.z} to ${batch.ez}`:"";
    const percent=(100*job.processed/job.plan.total).toFixed(1);
    const stats=job.plan.custom?`\nAverage successful batch load: ${job.loadedBatches?((job.successfulLoadingMs??0)/job.loadedBatches).toFixed(1)+" ms":"Not available"}\nBlock processing (excluding waits): ${((job.processingMs??0)/1000).toFixed(3)} seconds\nWork yields: ${job.workYields??0} (budget: ${job.budgetYields??0}, count only: ${job.countYields??0})\nLargest loaded batch: ${job.largestBatch??0} chunks`:"";
    return `Processed: ${job.processed.toLocaleString("en-US")} / ${job.plan.total.toLocaleString("en-US")} (${percent}%)\nGlass removed: ${job.applied.toLocaleString("en-US")} chunks\nNot processed: ${(p.total-job.processed).toLocaleString("en-US")} chunks\nSkipped: ${job.skipped.toLocaleString("en-US")} chunks${job.skippedLocations?.length?`\nFirst skipped chunk coordinates (X, Z): ${job.skippedLocations.join("; ")}`:""}\nLoaded batches: ${job.loadedBatches??0} / ${totalBatches}\nFinished batches: ${job.finishedBatches??0} / ${totalBatches}\nTime waiting for loading: ${(loadingMs/1000).toFixed(1)} seconds${stats}${location}\nElapsed: ${((Date.now()-job.started)/1000).toFixed(1)} seconds`;
}
function idleState() {
    return loader?.pending?"A previous Minecraft loading request is still pending. Save and reopen the world before retrying.":world.tickingAreaManager.hasTickingArea(AREA)?"A temporary loading area remains. Open Status to clean it up.":"No active generation.";
}
function state() {
    if(active) return `${capacityText(world.tickingAreaManager)}\n${active.cancelled?"Stopping":"Generating"}\nStage: ${active.phase}\n${details(active.plan,active.dimension)}\n${progress(active)}`;
    const idle=idleState();
    return capacityText(world.tickingAreaManager)+"\n"+(lastResult?idle+"\n\nLast operation:\n"+lastResult:idle);
}
function stop(id) { if(!permitted(player(id))) return; if(active) active.cancelled=true; tell(id,active?"Stop requested. The current work will stop at the next safe opportunity.":state()); }
function cleanup(id) {if(!permitted(player(id))) return; if(active){stop(id);return;}release(world.tickingAreaManager);tell(id,loader?.pending?"Temporary area cleanup attempted. A loading request is still pending; save and reopen the world before retrying.":"Temporary area cleanup complete.");}
async function start(id,x,z,radius,speed,batchMode,custom,approvedOptimized) {
    const p=player(id);
    if(!permitted(p)) return;
    let job;
    try {
        if(active) throw new Error("Generation is already running.");
        if(loadingManager().pending) throw new Error("A previous loading request is still pending. Save and reopen the world before retrying.");
        if(world.tickingAreaManager.hasTickingArea(AREA)) throw new Error("Open Status and clean up the temporary loading area before starting.");
        const dimension=p.dimension;
        if(dimension.id!=="minecraft:overworld") throw new Error("Generation is currently supported in the Overworld only.");
        const manager=world.tickingAreaManager;
        const capacity=manager.maxChunkCount-manager.chunkCount;
        const settings=approvedOptimized?optimizedPlan(x,z,radius,capacity,approvedOptimized.fixed):custom?customPlan(x,z,radius,capacity,custom):plan(x,z,radius,capacity,speed,batchMode);
        if(approvedOptimized && (settings.width!==approvedOptimized.width || settings.depth!==approvedOptimized.depth || settings.edgeWidth!==approvedOptimized.edgeWidth || settings.batchCount!==approvedOptimized.batchCount)) throw new Error("Available capacity changed. Open Optimized generation again to confirm the new batch size.");
        job={plan:settings,dimension,temporary:BlockPermutation.resolve("minecraft:glass"),processed:0,applied:0,skipped:0,started:Date.now(),cancelled:false,phase:"Preparing generation"};
        active=job;
        tell(id,details(settings,dimension));
        let last=system.currentTick;
        await run(job,manager,()=>system.waitTicks(1),()=>permitted(player(id)),(_job,first=false)=>{if(first||system.currentTick-last>=40){last=system.currentTick;tell(id,state());}},loadingManager());
        lastResult=`${job.cancelled?"Stopped":job.skipped?"Incomplete":"Finished"}\n${details(settings,dimension)}\n${progress(job)}\nSave and exit normally. Processed chunks are not a confirmed disk-save count.${job.skipped?"\nSome chunks had no safe placement position. Their chunks may not be saved.":""}`;
        tell(id,lastResult);
    } catch(e) {const result=`Generation failed: ${String(e)}${job?"\n"+details(job.plan,job.dimension)+"\n"+progress(job):""}`;if(job)lastResult=result;tell(id,result);}
    finally {if(active===job)active=undefined;}
}
// Busy chat or inventory screens are allowed a short, bounded opportunity to close.
async function show(id,form) {
    for(let i=0;i<4;i++) {
        const p=player(id);if(!permitted(p))return;
        const result=await form.show(p);
        if(!result.canceled)return result;
        if(result.cancelationReason!==FormCancelationReason.UserBusy)return;
        await system.waitTicks(10);
    }
    tell(id,"Close other screens, then open the menu again.");
}
async function menu(id) {
    if(menus.has(id)||!permitted(player(id)))return;
    menus.add(id);
    try {
        const actions=[
            ["optimized","Optimized generation"],
            ["advanced","Advanced configuration"],
            ["stop","Stop generation"],
            ["status","Status"]
        ];
        if(!hasMenuBook(player(id).getComponent("minecraft:inventory")?.container))actions.push(["book","Get missing menu book"]);
        actions.push(["help","How it works"]);
        const overview=active?(active.cancelled?"Stopping generation.":"Generation in progress."):idleState();
        const main=new ActionFormData().title("World Chunk Pre-Generator").body("Generates chunks around your starting location without moving you.\n\nOptimized generation selects settings automatically. Advanced configuration offers slower presets and manual settings.\n\n"+overview);
        for(const [,label] of actions)main.button(label);
        const choice=await show(id,main);
        if(!choice||!permitted(player(id)))return;
        const action=actions[choice.selection]?.[0];
        if(action==="stop"){stop(id);return;}
        if(action==="status"){
            const canClean=!active;
            const statusForm=new ActionFormData().title("Status").body(state()).button("Close");
            if(canClean)statusForm.button("Cleanup temporary loading area");
            const result=await show(id,statusForm);
            if(canClean&&result?.selection===1&&permitted(player(id))) {
                if(active)tell(id,"Generation is running. Use Stop generation before cleanup.");
                else cleanup(id);
            }
            return;
        }
        if(action==="book"){book(id);return;}
        if(action==="help"){
            await show(id,new ActionFormData().title("How it works").body("A chunk is 16 x 16 blocks. Radius is the number of chunks in each direction from your starting chunk. Radius 0 covers one chunk; radius 40 covers 81 x 81 chunks.\n\nOptimized generation chooses batch sizes automatically. If Minecraft struggles, use a slower speed preset or manual settings under Advanced configuration.\n\nThe pack loads groups of chunks, briefly places glass in clear air at the top of each chunk, then removes it. If the center is blocked, other positions are checked. Chunks without a safe position are skipped. Existing blocks are not replaced.\n\nBack up your world. Normal world simulation still occurs. Unexpected shutdown may leave glass behind. Stopped runs do not resume automatically. Save and exit normally before inspecting the world in Amulet.").button("Close"));return;
        }
        if(action!=="optimized"&&action!=="advanced")return;
        const optimized=action==="optimized";
        let tuning=false;
        if(!optimized){
            const mode=await show(id,new ActionFormData().title("Advanced configuration").body("Speed presets use ready-made settings to control workload. Manual settings let you choose batch sizes, pauses and processing limits yourself.\n\nIf generation causes lag, stop it and try a slower preset.").button("Speed presets").button("Manual settings").button("Cancel"));
            if(!mode||!permitted(player(id))||(mode.selection!==0&&mode.selection!==1))return;
            tuning=mode.selection===1;
        }
        const manager=world.tickingAreaManager;
        const capacity=manager.maxChunkCount-manager.chunkCount;
        const defaultSide=Math.max(1,Math.min(16,Math.floor(Math.sqrt(capacity))));
        const radiusLabel=`Chunk radius (0-${MAX_RADIUS}; chunks in each direction)`;
        const form=optimized?new ModalFormData().title("Optimized generation")
            .textField(radiusLabel,"40 = 81 x 81 chunks",{defaultValue:"40"})
            .dropdown("Loading layout (how groups of chunks are loaded)",["Fewer loading requests (recommended)","Fixed rectangles (simpler layout)"],{defaultValueIndex:0}):tuning?new ModalFormData().title("Manual settings")
            .textField(radiusLabel,"40 = 81 x 81 chunks",{defaultValue:"40"})
            .textField(`Batch width, X (1-${MAX_CUSTOM_SIDE}; ${capacity} chunks available)`,"16",{defaultValue:String(defaultSide)})
            .textField(`Batch depth, Z (1-${MAX_CUSTOM_SIDE}; width x depth must fit capacity)`,"16",{defaultValue:String(defaultSide)})
            .textField("Pause between batches (1-20 game ticks; higher = more time to settle)","1",{defaultValue:"1"})
            .textField(`Chunks per tick (1-${MAX_CUSTOM_WORK}; higher = more work at once)`,"256",{defaultValue:String(defaultSide*defaultSide)})
            .textField(`Work time budget (1-${MAX_CUSTOM_BUDGET} ms; higher = longer work intervals)`,"50",{defaultValue:"50"}):new ModalFormData().title("Speed presets")
            .textField(radiusLabel,"40 = 81 x 81 chunks",{defaultValue:"16"})
            .dropdown("Generation speed (higher speeds may cause lag)",SPEED_NAMES,{defaultValueIndex:2})
            .dropdown("Loading batch size (smaller groups reduce workload)",BATCH_NAMES,{defaultValueIndex:0});
        const response=await show(id,form);
        if(!response||!permitted(player(id)))return;
        const values=response.formValues??[];
        const [radius,speed,batchMode=0]=values;
        const custom=tuning?{width:values[1],depth:values[2],pause:values[3],perTick:values[4],budgetMs:values[5]}:undefined;
        const center=playerCenter(player(id).location);
        const currentCapacity=manager.maxChunkCount-manager.chunkCount;
        const settings=optimized?optimizedPlan(center.x,center.z,radius,currentCapacity,values[1]===1):custom?customPlan(center.x,center.z,radius,currentCapacity,custom):plan(center.x,center.z,radius,currentCapacity,speed,batchMode);
        const dimension=player(id).dimension;
        if(dimension.id!=="minecraft:overworld") throw new Error("Generation is currently supported in the Overworld only.");
        const confirm=await show(id,new ActionFormData().title("Confirm generation").body(details(settings,dimension)+"\n"+capacityText(manager)+(optimized?"\n\nBatch sizes are selected automatically within available capacity. This mode uses a one-tick pause and a 50 ms work budget. High workload may cause lag or loading failures. Use Advanced configuration for lower-workload settings.":tuning?"\n\nLarger batches, shorter pauses and higher work budgets may cause lag or loading failures. Minecraft is given time to settle between batches.":"")+(settings.total>=1000000?"\n\nWARNING: This region contains at least one million chunks. Generation may take a very long time and consume substantial storage. Stopped runs are not automatically resumed.":"")+"\n\nGlass is placed briefly in clear air, then removed. Other safe positions are checked if the center is obstructed; chunks without a safe position are reported as skipped. Unexpected shutdown may leave glass behind; normal world simulation still occurs. Back up your world before continuing.").button("Start generation").button("Cancel"));
        if(confirm?.selection===0 && permitted(player(id))) {
            if(player(id).dimension.id!==dimension.id){tell(id,"Dimension changed. Open generation settings again.");return;}
            void start(id,settings.x,settings.z,settings.radius,settings.speed,settings.batchMode,custom,optimized?settings:undefined);
        }
    } catch(e){tell(id,String(e));} finally{menus.delete(id);}
}
function scheduleMenu(id){system.run(()=>void menu(id));}
function command(registry,name,description,action) {
    registry.registerCommand({name:`wcp:${name}`,description,permissionLevel:CommandPermissionLevel.Admin,cheatsRequired:true},origin=>{
        const p=origin.sourceEntity;
        if(p?.typeId!=="minecraft:player")return {status:CustomCommandStatus.Failure,message:"Player required."};
        const id=p.id;system.run(()=>{try{if(permitted(player(id)))action(id);}catch(e){tell(id,String(e));}});
        return {status:CustomCommandStatus.Success};
    });
}
system.beforeEvents.startup.subscribe(({customCommandRegistry:r})=>{
    command(r,"menu","Opens the chunk generation menu.",menu);
    command(r,"book","Provides a vanilla menu book.",book);
    command(r,"status","Shows current generation progress.",id=>tell(id,state()));
    command(r,"stop","Stops generation.",stop);
    command(r,"cleanup","Removes the temporary loading area.",cleanup);
});
// The function alias avoids punctuation in the command the user types.
system.afterEvents.scriptEventReceive.subscribe(e=>{if(e.id==="wcp:menu" && e.sourceEntity?.typeId==="minecraft:player")scheduleMenu(e.sourceEntity.id);});
world.beforeEvents.itemUse.subscribe(e=>{
    if(marked(e.itemStack)&&permitted(e.source)){e.cancel=true;scheduleMenu(e.source.id);}
});
// A normal book may not emit an item-use event. Sneak is a separate vanilla input.
world.afterEvents.playerButtonInput.subscribe(e=>{
    if(e.button!==InputButton.Sneak||e.newButtonState!==ButtonState.Pressed||!permitted(e.player))return;
    const c=e.player.getComponent("minecraft:inventory")?.container;
    if(marked(c?.getItem(e.player.selectedSlotIndex)))scheduleMenu(e.player.id);
});

// The marked vanilla book is supplied on world entry or respawn, without replacing items.
function supplyBook(id) {
    system.run(()=>{try{book(id,true);}catch(e){console.warn(PREFIX+String(e));}});
}
world.afterEvents.worldLoad.subscribe(()=>{
    for(const p of world.getAllPlayers())supplyBook(p.id);
});
world.afterEvents.playerSpawn.subscribe(e=>supplyBook(e.player.id));
