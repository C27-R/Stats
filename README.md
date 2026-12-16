# Bonos NFL · modelo + bitácora

Página para ti y tus amigos con la probabilidad de que cada jugador cobre su bono de contrato, la capa de riesgo estilo Burry y una bitácora de tickets de apuestas. Todo corre gratis:

- **GitHub Actions** corre el modelo de martes a viernes a las 9:00 (hora de la Ciudad de México) con datos públicos de nflverse.
- **GitHub Pages** publica la página.
- **Supabase** guarda la bitácora de tickets y las fotos. Cada quien entra con su correo y solo ve lo suyo.
- **El lector de tickets en Claude** lee las fotos sin API key: subes las fotos, confirmas, descargas el CSV y lo importas en la página. Lo que Claude lee cuenta contra el uso de tu cuenta de Claude, no contra una API de pago.

```
modelo/
  modelo_bonos_nfl.py   el modelo (Monte Carlo + capa Burry + backtest)
  incentivos.csv        los bonos que se siguen: edítalo para agregar jugadores o momios
  calibracion.json      perillas ajustadas con la temporada pasada
  requirements.txt
docs/                   la página (GitHub Pages sirve esta carpeta)
  index.html
  config.js             aquí van la URL y la anon key de Supabase
  data/                 lo escribe el modelo: modelo.json y CSVs
supabase/
  schema.sql            tabla de tickets, reglas de acceso y bucket de fotos
  functions/leer-ticket opcional: leer tickets desde la página con la API de pago
.github/workflows/actualizar.yml
```

## 1. GitHub (10 min)

1. Crea un repositorio **público** llamado `nfl-bonos` (GitHub Pages gratis solo funciona en repos públicos; aquí no hay ningún secreto).
2. Sube esta carpeta completa.
3. **Settings → Pages → Build and deployment**: Source *Deploy from a branch*, Branch `main`, carpeta `/docs`. Guarda. En un par de minutos queda en `https://TU-USUARIO.github.io/nfl-bonos/`.
4. **Actions**: abre *Actualizar modelo* y dale **Run workflow** para probarlo. Si falla al hacer push, ve a **Settings → Actions → General → Workflow permissions** y elige *Read and write permissions*.

Desde ahí se actualiza solo. Para re-calibrar con la temporada pasada, corre el workflow a mano y marca la casilla de backtest.

## 2. Supabase: la bitácora (10 min)

1. Crea un proyecto en [supabase.com](https://supabase.com) (plan gratis).
2. **SQL Editor → New query**: pega todo `supabase/schema.sql` y dale **Run**.
3. **Authentication → URL Configuration**:
   - *Site URL*: `https://TU-USUARIO.github.io/nfl-bonos/`
   - *Redirect URLs*: agrega la misma dirección.
4. **Project Settings → API**: copia *Project URL* y la key *anon public* en `docs/config.js` y súbelo al repo.

Listo: en la sección *Mi bitácora* cada quien pone su correo, le llega un link y entra. Las reglas de `schema.sql` hacen que nadie vea los tickets ni las fotos de otro.

## 3. Leer tickets (sin API)

El lector vive en Claude: [Lector de tickets](https://claude.ai/artifact/2UVu33PyhtzeYUVDMtVTva) (el link también está en `docs/config.js`, y la página muestra un botón para abrirlo).

1. Abre el lector, toca **Subir o tomar fotos de tickets** (puedes elegir varias). Claude lee cada una y llena fecha, casa, apuesta, momio y monto.
2. Revisa, marca si lo respaldaba el modelo y su probabilidad, y guarda. Tus tickets se quedan en tu bitácora privada del lector; cuando se resuelvan, toca *Ganó* o *Perdió*.
3. **Descargar CSV** y en la página, sección *Mi bitácora*, **Importar CSV**.

Puedes reimportar el mismo CSV las veces que quieras: cada ticket trae una columna `ref`, así que los que ya están no se duplican y solo se actualiza lo que cambió (por ejemplo, el resultado). Si en la página ya ligaste un ticket a un bono del modelo, la importación no lo borra.

Para tus amigos: compárteles el lector desde el menú *Compartir* de Claude. Necesitan cuenta de Claude, y lo que lean usa su propia cuenta. Si con su nivel de acceso no se pueden guardar tickets ahí, el lector se los avisa: leen sus fotos, descargan el CSV y lo importan en la página.

### Opcional: leer desde la página con la API de pago

Solo si prefieres no pasar por el lector. Cuesta centavos por ticket.

1. Saca una API key en [console.anthropic.com](https://console.anthropic.com).
2. Instala la [CLI de Supabase](https://supabase.com/docs/guides/cli) y, dentro de esta carpeta:

```bash
supabase login
supabase link --project-ref TU-PROJECT-REF        # está en la URL del proyecto
supabase secrets set ANTHROPIC_API_KEY=sk-ant-...
supabase functions deploy leer-ticket
```

La key vive como secreto en Supabase, nunca en la página, y la función solo responde a personas con sesión iniciada. Por defecto usa `claude-sonnet-5-5`; para gastar menos: `supabase secrets set MODELO=claude-haiku-5-5`.

Luego pon `LEER_TICKETS: true` en `docs/config.js` para que aparezca el botón *Leer ticket con Claude*.

## Uso diario

- **Agregar un bono o un momio**: edita `modelo/incentivos.csv` desde GitHub (una fila por bono). `incremental` es lo que realmente gana de más, por si el bono es escalonado; las columnas `mercado_*` son opcionales y activan la comparación con la casa y el monto sugerido con Kelly. Después corre el workflow a mano o espera al siguiente día.
- **Registrar tickets**: léelos en el lector e importa el CSV, o captúralos a mano en la página. Ahí mismo puedes editar un ticket y elegir sobre qué bono del modelo era (llena la probabilidad sola).
- **Power BI**: el botón *Descargar CSV* de la bitácora y `docs/data/resultados_bonos_nfl.csv` se abren directo.
- **En tu compu**: `pip install -r modelo/requirements.txt` y `python modelo/modelo_bonos_nfl.py` imprime todo en la consola.

## A tener en cuenta

- Los montos y metas de los bonos salen de Spotrac, Action Network, Dimers y Yahoo/Front Office Sports. Los marcados como *verificar* en la letra chiquita no están confirmados.
- Supabase pausa los proyectos gratis que pasan una semana sin uso; se reactivan con un clic desde el panel.
- El correo de acceso de Supabase tiene un límite de envíos por hora; para un grupo de amigos sobra.
- Esto es un juego entre amigos, no asesoría financiera.
