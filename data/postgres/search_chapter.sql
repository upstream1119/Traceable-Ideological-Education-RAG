SELECT c.chunk_id, t.title AS textbook, h.title AS chapter, c.title,
       c.section_path, c.pdf_page, c.body,
       c.embedding <=> :'query_vector'::vector(512) AS distance
FROM zhizheng.chunks AS c
JOIN zhizheng.chapters AS h ON h.chapter_id = c.chapter_id
JOIN zhizheng.textbooks AS t ON t.textbook_id = h.textbook_id
WHERE t.textbook_id = :'textbook_id'
  AND h.chapter_id = :'chapter_id'
  AND c.embedding_snapshot = :'embedding_snapshot'
ORDER BY distance, c.chunk_id
LIMIT 3;
