-- Re-extraction replaces a document's candidates. Two extractor versions side by side would
-- be summed into one fact, so any document with more than one version fails the build.
select document_id, count(distinct extractor_version) as versions
from {{ ref('stg_fact_candidates') }}
group by document_id
having count(distinct extractor_version) > 1
