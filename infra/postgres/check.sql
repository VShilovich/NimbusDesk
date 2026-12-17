SELECT current_user, current_schema, current_setting('server_version') AS postgres,
       extversion AS pgvector FROM pg_extension WHERE extname = 'vector';

DO $$
DECLARE
    own_schema text := replace(current_user, 'nimbus_', '');
    other_schema text := CASE WHEN own_schema = 'agent' THEN 'domain' ELSE 'agent' END;
    sample vector(768) := array_fill(1::real, ARRAY[768])::vector;
BEGIN
    IF current_schema IS DISTINCT FROM own_schema
       OR NOT has_schema_privilege(own_schema, 'CREATE')
       OR has_schema_privilege(other_schema, 'USAGE') THEN
        RAISE EXCEPTION 'Unexpected schema privileges for %', current_user;
    END IF;
    IF vector_dims(sample) <> 768 OR abs(sample <=> sample) > 0.000001 THEN
        RAISE EXCEPTION 'Unexpected pgvector result';
    END IF;
END $$;
