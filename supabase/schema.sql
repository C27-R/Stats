-- Bitácora de tickets · Supabase
-- Pégalo completo en Supabase → SQL Editor → Run. Se puede correr más de una vez.
-- Cada persona que entra con su correo solo ve y edita SUS tickets y SUS fotos.

create table if not exists public.tickets (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid not null default auth.uid() references auth.users (id) on delete cascade,
  creado      timestamptz not null default now(),
  fecha       date not null default current_date,
  casa        text,                                   -- Caliente, Codere, casino…
  folio       text,
  descripcion text not null,                          -- evento y selección; parlays unidos con " + "
  tipo        text not null default 'sencilla' check (tipo in ('sencilla', 'parlay')),
  momio       integer not null check (momio <= -100 or momio >= 100),  -- americano: +590, -110
  monto       numeric(12, 2) not null check (monto > 0),
  resultado   text not null default 'pendiente'
              check (resultado in ('pendiente', 'ganada', 'perdida', 'anulada')),
  origen      text not null default 'corazonada' check (origen in ('modelo', 'corazonada')),
  incentivo   text,                                   -- clave del bono en modelo.json, si aplica
  p_modelo    numeric(5, 4) check (p_modelo between 0 and 1),  -- lo que decía el modelo al apostar
  foto_path   text,                                   -- ruta en el bucket "tickets"
  notas       text,
  ref         text                                    -- id del ticket en el lector de Claude (para reimportar sin duplicar)
);

alter table public.tickets add column if not exists ref text;
create index if not exists tickets_user_fecha on public.tickets (user_id, fecha desc);
create unique index if not exists tickets_user_ref on public.tickets (user_id, ref);

alter table public.tickets enable row level security;

drop policy if exists "tickets: leer los míos" on public.tickets;
create policy "tickets: leer los míos" on public.tickets
  for select to authenticated using (auth.uid() = user_id);

drop policy if exists "tickets: crear los míos" on public.tickets;
create policy "tickets: crear los míos" on public.tickets
  for insert to authenticated with check (auth.uid() = user_id);

drop policy if exists "tickets: editar los míos" on public.tickets;
create policy "tickets: editar los míos" on public.tickets
  for update to authenticated using (auth.uid() = user_id) with check (auth.uid() = user_id);

drop policy if exists "tickets: borrar los míos" on public.tickets;
create policy "tickets: borrar los míos" on public.tickets
  for delete to authenticated using (auth.uid() = user_id);

-- Fotos: bucket privado; cada quien solo en su carpeta  tickets/<su id>/archivo.jpg
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('tickets', 'tickets', false, 5242880, array['image/jpeg', 'image/png', 'image/webp'])
on conflict (id) do nothing;

drop policy if exists "fotos: subir las mías" on storage.objects;
create policy "fotos: subir las mías" on storage.objects
  for insert to authenticated
  with check (bucket_id = 'tickets' and (storage.foldername(name))[1] = auth.uid()::text);

drop policy if exists "fotos: ver las mías" on storage.objects;
create policy "fotos: ver las mías" on storage.objects
  for select to authenticated
  using (bucket_id = 'tickets' and (storage.foldername(name))[1] = auth.uid()::text);

drop policy if exists "fotos: borrar las mías" on storage.objects;
create policy "fotos: borrar las mías" on storage.objects
  for delete to authenticated
  using (bucket_id = 'tickets' and (storage.foldername(name))[1] = auth.uid()::text);
