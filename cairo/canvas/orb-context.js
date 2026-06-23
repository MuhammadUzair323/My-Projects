// canvas/orb-context.js
export function startOrb(canvas) {
  const ctx = canvas.getContext('2d');
  let orbitStep = 0;

  function animate() {
    // Clear canvas
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    
    // Draw orbit rings
    ctx.beginPath();
    ctx.arc(canvas.width/2, canvas.height/2, 100, orbitStep, orbitStep + Math.PI*2);
    ctx.strokeStyle = 'rgba(200,168,78,0.3)';
    ctx.lineWidth = 2;
    ctx.stroke();
    
    orbitStep += 0.01;
    requestAnimationFrame(animate);
  }

  animate();
}
