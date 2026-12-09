-- documents.kind 허용 값 갱신 (심화 1-1: 문서 1,696개 → 2,785개)
--
-- 왜 필요한가
--   심화 1-1에서 문서 종류(kind)에 domain(비경), enemy(적), material(육성 재료), growth(육성) 4종이 추가됐다.
--   schema.sql은 CREATE TABLE IF NOT EXISTS라서, 이미 만들어진 DB(예: Neon)의 documents 표에는
--   예전 7종 CHECK 제약이 그대로 남는다. 이 상태로 seed_documents.sql(BEGIN...COMMIT 한 덩어리)을 넣으면
--   새 4종 문서에서 제약 위반이 나고 2,785개 전부가 롤백된다.
--
-- 언제 실행하나
--   이미 만들어진 DB에서, schema.sql 다음 · seed_documents.sql 전에 한 번.
--   새로 만든 DB에서 실행해도 결과가 같아서 문제없다 (여러 번 실행해도 안전).
--
-- 실행 방법 (접속 주소는 코드에 쓰지 말고 .env의 DATABASE_URL로)
--   psql "$DATABASE_URL" -f db/schema.sql
--   psql "$DATABASE_URL" -f db/migrate_documents_kind.sql
--   psql "$DATABASE_URL" -f db/seed_documents.sql
--
-- 제약 이름: schema.sql처럼 칸에 바로 쓴 CHECK는 PostgreSQL이 "표_칸_check"로 이름을 붙인다 → documents_kind_check
-- 허용 값은 schema.sql의 documents.kind와 같아야 한다 (종류를 또 추가하면 두 파일을 함께 고친다)

BEGIN;   -- 지우기와 다시 만들기를 한 번에: 중간에 실패하면 원래 제약으로 되돌아간다

ALTER TABLE documents DROP CONSTRAINT IF EXISTS documents_kind_check;

ALTER TABLE documents ADD CONSTRAINT documents_kind_check CHECK (kind IN
    ('character', 'talent', 'constellation', 'weapon', 'artifact', 'patch', 'build_card',
     'domain', 'enemy', 'material', 'growth'));

COMMIT;
