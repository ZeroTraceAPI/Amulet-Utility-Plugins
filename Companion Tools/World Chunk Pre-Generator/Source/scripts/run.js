import {AREA,batches,batchCount} from "./plan.js";
import {pulseChunk} from "./persistence.js";
export function release(manager) {
    if (manager.hasTickingArea(AREA)) manager.removeTickingArea(AREA);
    if (manager.hasTickingArea(AREA)) throw new Error("Temporary area still exists. Open Status and clean up the temporary loading area before continuing.");
}
// Each loading request has a bounded wait. An unresolved request retains ownership of the area name.
// A late completion releases only that request's area, before another operation can start.
export function createLoader(manager, scheduler, warn, timeoutTicks=1200) {
    let pending;
    return {
        get pending() { return Boolean(pending); },
        async load(options, stopped) {
            if (pending) throw new Error("A previous loading request has not finished. Save and reopen the world before retrying.");
            const request={abandoned:false};
            pending=request;
            let timer;
            try {
                const started=scheduler.currentTick;
                let creation;
                try { creation=manager.createTickingArea(AREA,options); }
                catch(error) { pending=undefined; throw error; }
                const loading=Promise.resolve(creation).then(()=>settled(), error=>settled(error,true));
                function settled(error,failed=false) {
                    try {
                        if (request.abandoned) {
                            try { release(manager); } catch(e) { warn(`Temporary area cleanup failed: ${String(e)}`); }
                            return false;
                        }
                        if(failed) throw error;
                        return true;
                    } finally { pending=undefined; }
                }
                const limit=new Promise((resolve,reject)=>{
                    timer=scheduler.runInterval(()=>{
                        try {
                            if(stopped()) {request.abandoned=true;resolve(false);}
                            else if(scheduler.currentTick-started>=timeoutTicks) {
                                request.abandoned=true;
                                reject(new Error("Minecraft did not finish loading the current area. Save and reopen the world if the loading request remains pending."));
                            }
                        } catch(e) {request.abandoned=true;reject(e);}
                    },20);
                });
                return await Promise.race([loading,limit]);
            } finally {
                if(timer!==undefined) scheduler.clearRun(timer);
            }
        }
    };
}
export async function run(job,manager,wait,ownerPresent,report,loader,clock=Date.now) {
    const p=job.plan;
    const stopped=()=>job.cancelled || !ownerPresent();
    for(const batch of batches(p,job.dimension)) {
        if(stopped()) break;
        // Bounds and counts guard against an incomplete or invalid region before a batch is loaded.
        const before=job.processed;
        if(batch.x<p.x-p.radius||batch.ex>p.x+p.radius||batch.z<p.z-p.radius||batch.ez>p.z+p.radius||batch.x>batch.ex||batch.z>batch.ez||batch.count!==(batch.ex-batch.x+1)*(batch.ez-batch.z+1)||before+batch.count>p.total)throw new Error("Invalid chunk coverage. Generation stopped.");
        if(manager.hasTickingArea(AREA)) throw new Error("Previous temporary area still exists.");
        if(!manager.hasCapacity(batch.options)) throw new Error("Temporary ticking area capacity changed.");
        job.phase="Loading chunks";
        job.batch=batch;
        job.attemptedBatches=(job.attemptedBatches??0)+1;
        job.loadStarted=clock();
        if(job.attemptedBatches===1) report(job,true);
        let failure;
        try {
            let loaded,loadMs;
            try { loaded=await loader.load(batch.options,stopped); }
            finally { loadMs=Math.max(0,clock()-job.loadStarted);job.loadingMs=(job.loadingMs??0)+loadMs;job.loadStarted=undefined; }
            if(!loaded) break;
            job.loadedBatches=(job.loadedBatches??0)+1;
            job.successfulLoadingMs=(job.successfulLoadingMs??0)+loadMs;
            job.largestBatch=Math.max(job.largestBatch??0,batch.count);
            if(stopped()) break;
            job.phase="Processing chunks";
            let work=0;
            let sliceStart=clock();
            // Active processing time excludes pauses, including those during interrupted work.
            try {
                processing: for(let z=batch.z;z<=batch.ez;z++) {
                    for(let x=batch.x;x<=batch.ex;x++) {
                        if(job.cancelled) break processing;
                        const applied=pulseChunk(job.dimension,x,z,job.temporary);
                        if(applied) job.applied++;
                        else {
                            job.skipped++;
                            if((job.skippedLocations??=[]).length<10)job.skippedLocations.push(`${x}, ${z}`);
                        }
                        job.processed++;
                        work++;
                        // Work is bounded by both the selected chunk count and elapsed time.
                        // The final loaded tick also serves as the last work slice's pause.
                        const elapsed=Math.max(0,clock()-sliceStart);
                        if((work>=p.perTick || elapsed>=p.budgetMs) && (x!==batch.ex || z!==batch.ez)) {
                            job.processingMs=(job.processingMs??0)+elapsed;
                            job.workYields=(job.workYields??0)+1;
                            if(elapsed>=p.budgetMs) job.budgetYields=(job.budgetYields??0)+1;
                            else job.countYields=(job.countYields??0)+1;
                            sliceStart=undefined;
                            await wait();
                            if(stopped()) break processing;
                            work=0;
                            sliceStart=clock();
                        }
                    }
                }
            } finally {
                if(sliceStart!==undefined) job.processingMs=(job.processingMs??0)+Math.max(0,clock()-sliceStart);
            }
            // The final tick allows the loaded area to settle before release.
            job.phase="Finishing batch";
            await wait();
        } catch(error) {
            failure=new Error(`${job.phase} (chunk X ${batch.x} to ${batch.ex}, Z ${batch.z} to ${batch.ez}): ${String(error)}`);
            throw failure;
        } finally {
            job.phase="Releasing temporary area";
            try { release(manager); } catch(error) {
                throw new Error(`${failure?String(failure)+"\n":""}Temporary area cleanup failed: ${String(error)}`);
            }
        }
        if(!stopped() && job.processed-before!==batch.count)throw new Error("Incomplete batch coverage.");
        if(job.processed-before===batch.count)job.finishedBatches=(job.finishedBatches??0)+1;
        report(job);
        if(stopped()) break;
        job.phase="Waiting for next batch";
        for(let t=0;t<p.pause && !stopped();t++) await wait();
    }
    job.cancelled=stopped();
    // A finished run accounts for every planned chunk and every completed batch.
    if(!job.cancelled && (job.processed!==p.total||job.applied+job.skipped!==p.total||job.finishedBatches!==batchCount(p)))throw new Error("Incomplete region coverage. Generation did not finish.");
}
