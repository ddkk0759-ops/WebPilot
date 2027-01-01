// Preserve numbered marks and independent target overlays when magnifying evidence.
const viewer = document.querySelector("dialog.viewer");
const framePane = viewer.querySelector(".viewer-canvas");
const frameControl = key => viewer.querySelector(`[data-frame="${key}"]`);
let frameImages = [], frameIndex = 0;

function showFrame(index, reset) {
  frameIndex = (index + frameImages.length) % frameImages.length;
  const photo = frameImages[frameIndex];
  const frame = framePane.firstElementChild;
  frame.replaceChildren(photo.cloneNode());
  const mark = photo.parentElement.querySelector(".target-box");
  if (mark) frame.append(mark.cloneNode());
  const both = frameImages.length > 1;
  const heading = photo.closest("article")?.querySelector("h3")?.textContent?.trim();
  const title = [both && (frameIndex+1)+" / "+frameImages.length,heading && !photo.alt.includes(heading.split(" · ")[0]) && heading,photo.alt].filter(Boolean).join(" · ");
  viewer.querySelector("#frame-caption").textContent = title;
  frameControl("previous").hidden = frameControl("next").hidden = !both;
  if (reset) {
    setFrameZoom(false);
    framePane.scrollTo(0,0);
  }
}

function setFrameZoom(active) {
  // Keep the same region in view while comparing two screenshots.
  const x=(framePane.scrollLeft+framePane.clientWidth/2)/Math.max(1,framePane.scrollWidth);
  const y=(framePane.scrollTop+framePane.clientHeight/2)/Math.max(1,framePane.scrollHeight);
  const button=frameControl("zoom");
  framePane.classList.toggle("zoomed",active);
  button.setAttribute("aria-pressed",String(active));
  button.textContent=active ? "适应窗口" : "放大";
  if (viewer.open) framePane.scrollTo(x*framePane.scrollWidth-framePane.clientWidth/2,y*framePane.scrollHeight-framePane.clientHeight/2);
}

frameControl("close").onclick = () => viewer.close();
frameControl("next").onclick = () => showFrame(frameIndex+1,false);
frameControl("previous").onclick = () => showFrame(frameIndex-1,false);
frameControl("zoom").onclick = () => setFrameZoom(!framePane.classList.contains("zoomed"));
viewer.addEventListener("keydown", event => {
  if (event.target===framePane || frameImages.length<2 || event.altKey || event.metaKey || event.ctrlKey) return;
  if (event.key==="ArrowLeft" || event.key==="ArrowRight") {
    event.preventDefault();
    showFrame(frameIndex+(event.key==="ArrowRight" ? 1 : -1),false);
  }
});
viewer.addEventListener("click", event => {
  if (event.target!==viewer) return;
  const box=viewer.getBoundingClientRect();
  if (event.clientX<box.left || event.clientX>box.right || event.clientY<box.top || event.clientY>box.bottom) viewer.close();
});
viewer.addEventListener("close", () => {
  if (!viewer.open) framePane.firstElementChild.replaceChildren();
});

function enableFrameViewer() {
  frameImages=[...main.querySelectorAll(".witness img,.row-preview img")];
  frameImages.forEach((photo,index)=>{
    if(photo.parentElement.classList.contains("row-preview")){
      const holder=document.createElement("div");
      holder.className="frame-holder";
      photo.replaceWith(holder);
      holder.append(photo);
    }
    const button=document.createElement("button");
    button.type="button";
    button.className="open-frame";
    button.setAttribute("aria-haspopup","dialog");
    button.setAttribute("aria-label","放大查看"+photo.alt);
    button.innerHTML='<span aria-hidden="true">放大 ↗</span>';
    button.onclick=()=>{
      showFrame(index,true);
      viewer.showModal();
      framePane.scrollTo(0,0);
    };
    photo.parentElement.append(button);
  });
}
