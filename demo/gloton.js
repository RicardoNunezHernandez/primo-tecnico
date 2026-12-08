// Falla sembrada para la demo: un "actualizador" que se come el CPU y la RAM.
// Corre como C:\PrimoDemo\bin\actualizador_falso.exe (copia de node.exe).
// Uso: actualizador_falso.exe gloton.js [MB de RAM] [hilos]
// Corre a prioridad normal: en Windows 11, con prioridad baja el sistema lo frena
// casi por completo (EcoQoS). Para que la voz no se trabe, Primo Técnico sube SU
// propia prioridad a "por encima de lo normal".
const { Worker, isMainThread } = require('worker_threads');
const os = require('os');

if (isMainThread) {
  const mb = Number(process.argv[2] || 500);
  const hilos = Number(process.argv[3] || Math.max(1, os.cpus().length - 2));
  // Primero los hilos (el CPU sube de inmediato aunque la RAM esté apretada)...
  for (let i = 0; i < hilos; i++) new Worker(__filename);
  // ...y luego la memoria, de 50 en 50 MB, rellenada para que cuente como uso real.
  const bloques = [];
  const reservar = () => {
    if (bloques.length * 50 >= mb) return;
    try { bloques.push(Buffer.alloc(50 * 1024 * 1024, 1)); } catch (e) { return; }
    setTimeout(reservar, 200);
  };
  reservar();
  setInterval(() => bloques.length, 60000); // mantener vivo el proceso y la memoria
} else {
  // Bucle ocupado: cálculo inútil sin fin.
  let x = 0;
  for (;;) { x = (x + Math.sqrt(x + 1)) % 1e9; }
}
