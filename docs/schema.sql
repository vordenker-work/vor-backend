-- Compare public application DDL independently of Alembic's revision marker.
SELECT table_name, 'column' AS kind, column_name AS name,
       concat_ws('|', ordinal_position, udt_name, character_maximum_length,
                 is_nullable, column_default, is_identity, is_generated) AS definition
FROM information_schema.columns
WHERE table_schema = 'public' AND table_name <> 'alembic_version'
UNION ALL
SELECT rel.relname, 'constraint', con.conname, pg_get_constraintdef(con.oid)
FROM pg_constraint con JOIN pg_class rel ON rel.oid = con.conrelid
WHERE rel.relnamespace = 'public'::regnamespace AND rel.relname <> 'alembic_version'
UNION ALL
SELECT tablename, 'index', indexname, indexdef
FROM pg_indexes
WHERE schemaname = 'public' AND tablename <> 'alembic_version'
ORDER BY 1, 2, 3;
