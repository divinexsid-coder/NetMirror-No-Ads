// Add the entrance animation
const entranceAnimation = (dot) => {
  const startAngle = Math.random() * 2 * Math.PI;
  const startRadius = 92 * (1 + (Math.random() * 43758.5453 - 0.5) * 0.06);
  const startTime = Math.random() * 0.45 + (1 - Math.random() * 0.45) / 0.55;
  const startProgress = Math.random() * 0.55;
  const startX = 92 * Math.cos(startAngle);
  const startY = 92 * Math.sin(startAngle);
  dot.position.set(startX, startY, 0);
  dot.userData.startAngle = startAngle;
  dot.userData.startRadius = startRadius;
  dot.userData.startTime = startTime;
  dot.userData.startProgress = startProgress;
  const animate = (time) => {
    const elapsedTime = time - startTime;
    const progress = Math.min(1, (elapsedTime - startTime) / (2.6 * 0.55));
    const ease = THREE.MathUtils.easeOutCubic(progress);
    const position = THREE.MathUtils.lerp(dot.position, dot.userData.homePosition, ease);
    position.x += (Math.sin(startAngle + 40 * time) * 0.3) * Math.sin(ease * Math.PI) * 0.45;
    position.y += (Math.cos(startAngle + 31 * time) * 0.3) * Math.sin(ease * Math.PI) * 0.45;
    position.z += 0.9 + (Math.random() * 43758.5453 - 0.5) * 1.4 * Math.sin(ease * Math.PI) * 0.45;
    dot.position.copy(position);
    if (progress < 1) {
      requestAnimationFrame(animate);
    }
  };
  animate(startTime);
};

// Add the glint
const glintAnimation = (dot) => {
  const glintStart = 2.34;
  const glintDuration = 2.2;
  const glintEnd = glintStart + glintDuration;
  const glintProgress = (clock.getElapsedTime() - glintStart) / glintDuration;
  if (glintProgress > 0 && glintProgress < 1) {
    const glintX = THREE.MathUtils.lerp(-0.15, 0.15, glintProgress);
    const glintDots = dots.filter((d) => d.userData.type === 'leaf' || d.userData.type === 'visor');
    glintDots.forEach((d) => {
      const distance = Math.abs(d.position.x - glintX);
      if (distance < 0.09) {
        d.userData.glint = THREE.MathUtils.lerp(0, 1.2, (0.09 - distance) / 0.09);
      }
    });
  }
};

// Add the shine
const shineAnimation = (dot) => {
  const shineStart = 2.34;
  const shineDuration = 2.2;
  const shineEnd = shineStart + shineDuration;
  const shineProgress = (clock.getElapsedTime() - shineStart) / shineDuration;
  if (shineProgress > 0 && shineProgress < 1) {
    const shineX = -dot.position.x * 0.5 - 7.4 * (1 - Math.pow(shineProgress, 2));
    const shineDots = dots.filter((d) => d.position.x < shineX);
    shineDots.forEach((d) => {
      const distance = Math.abs(d.position.x + dot.position.x * 0.5);
      d.userData.shine = Math.exp(-distance * distance * 4);
    });
  }
};

// Add the cursor interactions
document.addEventListener('pointermove', (event) => {
  const cursorPosition = new THREE.Vector2();
  if (document.pointerLockElement === document.body) {
    cursorPosition.x = (event.clientX / window.innerWidth) * 2 - 1;
    cursorPosition.y = -(event.clientY / window.innerHeight) * 2 + 1;
    cursorLight.position.lerp(
      new THREE.Vector3(cursorPosition.x * 2.8, cursorPosition.y * 2.8 - 0.68, 1.6),
      0.5
    );
    model.rotation.y = cursorPosition.x * 0.25 + 0.75 * assembleProgress;
    model.rotation.x = cursorPosition.y * assembleProgress;
  } else {
    cursorLight.position.lerp(
      new THREE.Vector3(1.9 * Math.sin(0.45 * clock.getElapsedTime()), 0.5 + 0.8 * Math.cos(0.33 * clock.getElapsedTime()), 1.6),
      0.5
    );
    model.rotation.y = 0.35 * Math.sin(0.45 * clock.getElapsedTime());
    model.rotation.x = 0.12 * Math.cos(0.33 * clock.getElapsedTime());
  }
});

// Handle reduced motion preferences
if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
  model.rotation.y = 0;
  model.rotation.x = 0;
  cursorLight.intensity = 1;
  cursorLight.position.set(-1.4, 1.2, 1.6);
  dust.rotation.y = 0;
}

// Handle errors
xhr.onerror = () => {
  document.getElementById('counter').textContent = 'Could not load';
  document.querySelector('.label').textContent = 'Refresh to try again';
};
