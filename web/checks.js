// Vectors may lie on the far image edge. Pixel centers must be inside it.
export function confirmCoordinates(raw,meta) {
  const {width:w,height:h}=meta;
  let total=0,bad=0,first="",outside=0;
  let left,top,right,bottom,invalid;
  function start(){
    left=top=Infinity;
    right=bottom=-Infinity;
    invalid=false;
  }
  function point(q,center=false){
    const xy=Array.isArray(q?.[0]) && q.length===1?q[0]:q;
    if(!Array.isArray(xy) || xy.length!==2 || !xy.every(Number.isFinite))
      throw Error("标注坐标无效，请检查文件格式");
    const [x,y]=xy;
    left=Math.min(left,x); top=Math.min(top,y);
    right=Math.max(right,x); bottom=Math.max(bottom,y);
    if(x<0 || y<0 || (center?x>=w || y>=h:x>w || y>h)){
      invalid=true;
      if(!first)first="("+x+", "+y+")";
    }
  }
  function finish(){
    if(left===Infinity)return;
    total++;
    if(invalid){
      bad++;
      if(left>=w || top>=h || right<0 || bottom<0)outside++;
    }
  }
  if(raw.annotation){
    for(const a of Object.values(raw.annotation)){
      start();
      for(const q of a.location)point(q);
      for(const ring of a.holes || [])for(const q of ring)point(q);
      finish();
    }
  }else{
    for(const key of ["nucleus_info","contour_info","nucleus_diff_info"]){
      const group=raw[key];
      if(!group)continue;
      const n=Math.max(group.center?.length||0,group.contour?.length||0);
      for(let i=0;i<n;i++){
        start();
        if(group.center)point(group.center[i],true);
        for(const q of group.contour?.[i] || [])point(q);
        finish();
      }
    }
  }
  const issues=[];
  if(bad)issues.push(total+" 条标注中有 "+bad+" 条越界，首个越界坐标 "+first+"。");
  if(raw.heatmap_info){
    const step=Number(raw.properties?.heatmap_info?.downsample ?? 1);
    if(!Number.isFinite(step) || step<=0)throw Error("热图缩放倍数无效");
    for(const map of Object.values(raw.heatmap_info)){
      const {x=0,y=0,width,height}=raw.properties?.heatmap_info||{};
      if(![x,y].every(Number.isFinite) || [width,height].some(n=>n!=null&&(!Number.isFinite(n)||n<=0)))throw Error("热图位置或尺寸无效");
      if(x<0||y<0||x+(width??0)>w||y+(height??0)>h||map.length>Math.ceil((h-y)/step) || map[0]?.length>Math.ceil((w-x)/step)){
        issues.push("热图按缩放倍数还原后超出图像范围。");break;
      }
    }
  }
  if(!issues.length)return true;
  const info=meta.name+"（"+w+" × "+h+" px）\n"+issues.join("\n");
  if(total && outside===total)throw Error(info+"\n全部标注均在图外，已停止导入。请核对切片和原图坐标。");
  return confirm(info+"\n请核对图像、倍率和坐标原点。仍按原坐标导入吗？不会自动裁剪或缩放。");
}
