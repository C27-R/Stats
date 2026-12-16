// Datos de tu proyecto de Supabase (Project Settings → API).
// La "anon public" key es pública a propósito: la seguridad la ponen las reglas (RLS) de schema.sql.
// Nunca pongas aquí la "service_role" key ni ninguna API key.
window.CONFIG = {
  SUPABASE_URL: "",       // p. ej. "https://abcdefgh.supabase.co"
  SUPABASE_ANON_KEY: "",  // empieza con "eyJ..."
  // Lector de tickets en Claude: lee las fotos sin API key y exporta el CSV que importas aquí
  LECTOR_URL: "https://claude.ai/artifact/2UVu33PyhtzeYUVDMtVTva",
  LEER_TICKETS: false     // true solo si despliegas la función opcional leer-ticket (usa API de pago)
};
