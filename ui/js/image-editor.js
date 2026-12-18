/** Brush selection exported as a grayscale mask; no image data leaves the local server. */
export async function selectImage(image) {
  const picture = new Image(); picture.src = image.url;
  await picture.decode();
  const dialog = document.createElement('dialog'); dialog.className = 'image-editor';
  dialog.innerHTML = `<h2>Select an area</h2><p>Paint the part to change. For background removal, paint the subject to KEEP.</p>
    <div class="selection-controls"><label>Brush <input aria-label="Brush size" type="range" min="3" max="150" value="35"></label>
    <button type="button" data-action="erase">Eraser: off</button><button type="button" data-action="invert">Invert</button>
    <button type="button" data-action="clear">Clear</button></div><canvas aria-label="Paint selection"></canvas>
    <p class="selection-status">Nothing selected yet.</p><button type="button" data-action="cancel">Cancel</button>
    <button type="button" data-action="save">Use selection</button>`;
  const canvas = dialog.querySelector('canvas');
  canvas.width = picture.naturalWidth; canvas.height = picture.naturalHeight;
  const mask = document.createElement('canvas'); mask.width = canvas.width; mask.height = canvas.height;
  const ctx = canvas.getContext('2d'), m = mask.getContext('2d', {willReadFrequently:true});
  m.fillStyle = 'black'; m.fillRect(0,0,mask.width,mask.height);
  let erase = false, drawing = false, previous = null;
  const status = dialog.querySelector('.selection-status');
  function render() {
    ctx.drawImage(picture,0,0);
    const pixels = m.getImageData(0,0,mask.width,mask.height);
    for (let i=0;i<pixels.data.length;i+=4) {
      const alpha = pixels.data[i]; pixels.data[i]=255; pixels.data[i+1]=50; pixels.data[i+2]=80; pixels.data[i+3]=alpha*.45;
    }
    const overlay = document.createElement('canvas'); overlay.width=mask.width; overlay.height=mask.height;
    overlay.getContext('2d').putImageData(pixels,0,0); ctx.drawImage(overlay,0,0);
  }
  function paint(e) {
    const bounds = canvas.getBoundingClientRect();
    const point = [(e.clientX-bounds.left)*canvas.width/bounds.width,(e.clientY-bounds.top)*canvas.height/bounds.height];
    m.strokeStyle = erase ? 'black' : 'white'; m.fillStyle = m.strokeStyle;
    const radius = Number(dialog.querySelector('input').value)*canvas.width/bounds.width/2;
    m.lineWidth = radius*2; m.lineCap='round'; m.beginPath(); m.moveTo(...(previous || point)); m.lineTo(...point); m.stroke();
    m.beginPath();m.arc(...point,radius,0,Math.PI*2);m.fill(); previous=point; render(); status.textContent='Selection updated.';
  }
  canvas.onpointerdown = e => { drawing=true;previous=null;canvas.setPointerCapture(e.pointerId);paint(e); };
  canvas.onpointermove = e => { if(drawing)paint(e); };
  canvas.onpointerup = canvas.onpointercancel = () => {drawing=false;previous=null;};
  dialog.querySelector('[data-action="erase"]').onclick = e => {erase=!erase;e.target.textContent='Eraser: '+(erase?'on':'off');};
  dialog.querySelector('[data-action="clear"]').onclick = () => {m.fillStyle='black';m.fillRect(0,0,mask.width,mask.height);render();status.textContent='Nothing selected yet.';};
  dialog.querySelector('[data-action="invert"]').onclick = () => {
    const pixels=m.getImageData(0,0,mask.width,mask.height);
    for(let i=0;i<pixels.data.length;i+=4) for(let c=0;c<3;c++)pixels.data[i+c]=255-pixels.data[i+c];
    m.putImageData(pixels,0,0);render();status.textContent='Selection inverted.';
  };
  document.body.append(dialog);dialog.showModal();render();
  return new Promise(resolve => {
    let busy=false;
    const finish = value => {dialog.close();dialog.remove();resolve(value);};
    dialog.oncancel = e => {e.preventDefault();if(!busy)finish(null);};
    dialog.querySelector('[data-action="cancel"]').onclick = () => {if(!busy)finish(null);};
    dialog.querySelector('[data-action="save"]').onclick = async () => {
      if(busy)return;
      if(!m.getImageData(0,0,mask.width,mask.height).data.some((v,i)=>i%4===0 && v>0)) {
        status.textContent='Paint an area before saving.';return;
      }
      busy=true;status.textContent='Saving selection…';
      try {
        const blob=await new Promise(resolveBlob=>mask.toBlob(resolveBlob,'image/png'));
        const response=await fetch('/api/images',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'image/png'},body:blob});
        const result=await response.json();if(!response.ok)throw new Error(result.error || 'Selection upload failed.');
        finish({...result,maskFor:image.id});
      } catch(error) {status.textContent=error.message;} finally {busy=false;}
    };
  });
}
