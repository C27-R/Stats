// Supabase Edge Function: lee la foto de un ticket de apuesta con la API de Claude
// y devuelve los campos para prellenar la bitácora.
//
// Despliegue (una vez):
//   supabase secrets set ANTHROPIC_API_KEY=sk-ant-...
//   supabase functions deploy leer-ticket
// Opcional: supabase secrets set MODELO=claude-haiku-5-5   (más barato; por defecto sonnet)
//
// Solo responde a usuarios con sesión iniciada (Supabase verifica el JWT antes de
// llegar aquí), así nadie de fuera puede gastar tu API key.

const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
};

const INSTRUCCIONES = `Eres un lector de tickets de apuestas deportivas (casinos y casas de México y EE. UU.).
Lee la imagen y devuelve SOLO un objeto JSON, sin texto antes ni después, con estas llaves:
{
  "fecha": "YYYY-MM-DD" o null,
  "casa": nombre de la casa o casino, o null,
  "folio": número de ticket, o null,
  "tipo": "sencilla" o "parlay",
  "descripcion": evento y selección en pocas palabras (p. ej. "Hunter Henry 6+ recepciones · NE @ KC"); en un parlay une las selecciones con " + ",
  "momio": momio TOTAL en formato americano como entero (p. ej. 590 o -110); si viene decimal (6.90) conviértelo; null si no se ve,
  "monto": cantidad apostada como número, o null,
  "pago_potencial": pago total posible como número, o null,
  "resultado": "pendiente", "ganada", "perdida" o "anulada" (solo si el ticket lo dice; si no, "pendiente")
}
Si un dato no se lee con claridad, pon null. No inventes datos.`;

function respuesta(cuerpo: unknown, status = 200) {
  return new Response(JSON.stringify(cuerpo), {
    status,
    headers: { ...CORS, "Content-Type": "application/json" },
  });
}

Deno.serve(async (req: Request) => {
  if (req.method === "OPTIONS") return new Response("ok", { headers: CORS });
  if (req.method !== "POST") return respuesta({ error: "Usa POST" }, 405);

  const apiKey = Deno.env.get("ANTHROPIC_API_KEY");
  if (!apiKey) return respuesta({ error: "Falta el secreto ANTHROPIC_API_KEY en Supabase" }, 500);

  let imagen: string, mediaType: string;
  try {
    const body = await req.json();
    imagen = String(body.imagen ?? "");
    mediaType = String(body.media_type ?? "image/jpeg");
  } catch {
    return respuesta({ error: "Cuerpo inválido" }, 400);
  }
  if (!imagen) return respuesta({ error: "Falta la imagen" }, 400);
  if (!["image/jpeg", "image/png", "image/webp"].includes(mediaType)) {
    return respuesta({ error: "Formato no soportado" }, 400);
  }
  if (imagen.length > 7_000_000) return respuesta({ error: "Imagen demasiado grande" }, 413);

  const r = await fetch("https://api.anthropic.com/v1/messages", {
    method: "POST",
    headers: {
      "x-api-key": apiKey,
      "anthropic-version": "2023-06-01",
      "content-type": "application/json",
    },
    body: JSON.stringify({
      model: Deno.env.get("MODELO") ?? "claude-sonnet-5-5",
      max_tokens: 1024,
      messages: [{
        role: "user",
        content: [
          { type: "image", source: { type: "base64", media_type: mediaType, data: imagen } },
          { type: "text", text: INSTRUCCIONES },
        ],
      }],
    }),
  });

  if (!r.ok) {
    const detalle = await r.text();
    console.error("Anthropic", r.status, detalle);
    return respuesta({ error: `La API respondió ${r.status}` }, 502);
  }

  const data = await r.json();
  const texto: string = (data.content ?? []).filter((c: { type: string }) => c.type === "text")
    .map((c: { text: string }) => c.text).join("");
  const ini = texto.indexOf("{");
  const fin = texto.lastIndexOf("}");
  if (ini < 0 || fin <= ini) return respuesta({ error: "No pude leer el ticket", texto }, 422);
  try {
    return respuesta(JSON.parse(texto.slice(ini, fin + 1)));
  } catch {
    return respuesta({ error: "No pude leer el ticket", texto }, 422);
  }
});
