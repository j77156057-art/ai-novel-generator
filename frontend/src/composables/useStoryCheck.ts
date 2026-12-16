import {ref} from "vue";
import {api} from "@/api/client";

export function useStoryCheck(pid:number){
  const status=ref("");
  let latest=0;
  async function afterChapter(label?:string|null){
    const token=++latest;
    status.value="";
    const chapter=Number(/第\s*(\d+)\s*章/.exec(label||"")?.[1]);
    if(!chapter)return;
    try{
      const room=await api.storyRoom(pid);
      if(!room.automation?.enabled||token!==latest)return;
      const due=room.checks.filter(c=>c.chapter===chapter&&c.task);
      if(!due.length)return;
      const unresolved=due.filter(c=>c.review&&c.review.result!=="resolved").length;
      const detail=due.some(c=>c.task==="failed")?"复核未完成，请重试":
        due.some(c=>!c.review)?"已安排后台伏笔复核":unresolved?unresolved+" 条仍待推敲":"均有兑现依据";
      status.value="第 "+chapter+" 章 · "+detail;
    } catch{
      if(token===latest)status.value="暂时无法查询复核状态";
    }
  }
  return {status,afterChapter};
}
