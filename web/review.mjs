export function exportReviews(packageData, reviews, reviewer, role, now) {
  if (!reviewer.trim() || !role) throw new Error('검토자와 검토 관점을 입력해 주세요.');
  return {...packageData, evaluation_status:'HUMAN_REVIEW_EXPORT', reviewer:reviewer.trim(),
    reviewer_role:role, exported_at:now,
    reviewed_count:packageData.rows.filter(row => reviews[row.row_id]?.status === 'HUMAN_REVIEWED').length,
    rows:packageData.rows.map(row => ({...row, human_review:reviews[row.row_id] || null}))};
}

export function finishReview(answers, comment, reviewer, role, now) {
  if (!reviewer.trim() || !role || ['intervention','value','evidence','repetition','attention']
      .some(key => !answers[key])) throw new Error('검토자·관점과 다섯 항목을 모두 선택해 주세요.');
  return {status:'HUMAN_REVIEWED', reviewer:reviewer.trim(), reviewer_role:role,
    reviewed_at:now, answers:{...answers}, comment:comment.trim()};
}

if (typeof document !== 'undefined') {
  const data = JSON.parse(document.getElementById('review-data').textContent);
  const $ = id => document.getElementById(id);
  const reviews = {}, drafts = {};
  let index = 0;
  const questions = [
    ['intervention','이 시점에 AI는 어떻게 하는 것이 좋았나요?', [['SHOW','말할 가치가 있음'],['WAIT','기다리는 것이 나음'],['DEFER','근거·시점 확인이 더 필요함'],['UNSURE','판단 어려움']]],
    ['value','부모에게 새로운 통찰이나 쓸 만한 방법이 있나요?', [['YES','있음'],['NO','없음 / 단순 되풀이'],['UNSURE','판단 어려움'],['NA','메시지 없음 / 해당 없음']]],
    ['evidence','대화와 출처가 실제 설명을 뒷받침하나요?', [['YES','뒷받침함'],['NO','과장·오해·근거 부족'],['UNSURE','별도 확인 필요'],['NA','해당 없음']]],
    ['repetition','이전 질문·코칭과 의미가 반복되나요?', [['YES','반복됨'],['NO','반복되지 않음'],['UNSURE','판단 어려움'],['NA','해당 없음']]],
    ['attention','부모가 대화 중 읽을 만한 분량과 시점인가요?', [['YES','적절함'],['NO','길거나 방해가 됨'],['UNSURE','실제 사용 확인 필요'],['NA','해당 없음']]],
  ];
  for (const [key, title, options] of questions) {
    const label = document.createElement('label'); label.textContent = title;
    const select = document.createElement('select'); select.id = key;
    select.add(new Option('미선택', ''));
    for (const [value, text] of options) select.add(new Option(text, value));
    label.append(select); $('questions').append(label);
  }
  function draft() {
    drafts[data.rows[index].row_id] = {answers:Object.fromEntries(questions.map(([key]) => [key,$(key).value])), comment:$('comment').value};
  }
  function render() {
    const row = data.rows[index], output = row.model_output, prediction = row.engine_result;
    $('progress').textContent = `${index+1} / ${data.rows.length} · 완료 ${Object.keys(reviews).length}`;
    $('prev').disabled = index === 0; $('next').disabled = index === data.rows.length-1;
    $('topic').textContent = row.topic;
    $('conversation').replaceChildren();
    const cited = new Set(output?.guidance?.evidence_turn_ids || []);
    for (const turn of row.conversation) {
      const p = document.createElement('p'); p.className = cited.has(turn.turn_id) ? 'turn evidence' : 'turn';
      p.textContent = `${turn.speaker} · ${turn.turn_id}\n${turn.text}`; $('conversation').append(p);
    }
    $('history').textContent = JSON.stringify(row.previous_guidance,null,2);
    $('decision').textContent = `엔진 결정: ${prediction.decision || '기록 없음'} · ${(prediction.reason_codes || []).join(', ')}`;
    $('guidance').textContent = output?.guidance?.message || (output ? '모델 guidance = null' : '모델 응답 기록 없음');
    $('error').textContent = prediction.error ? `실행 오류: ${prediction.error} — 정상적인 침묵과 구별해서 검토하세요.` : '';
    $('raw').textContent = JSON.stringify({source:data.sources.find(s => s.source_id === row.source_id),
      state_version:row.context_version,model_output:output,provided_knowledge:row.provided_knowledge,
      provided_family_context:row.provided_family_context||[],historical_evidence:row.historical_evidence||[]},null,2);
    const saved = drafts[row.row_id] || reviews[row.row_id];
    for (const [key] of questions) $(key).value = saved?.answers[key] || '';
    $('comment').value = saved?.comment || '';
    $('row-status').textContent = reviews[row.row_id] ? '사람 검토 완료 · 수정 후 다시 완료 가능' : '미검토';
  }
  $('prev').onclick = () => {draft(); index--; render();};
  $('next').onclick = () => {draft(); index++; render();};
  function changed() {
    delete reviews[data.rows[index].row_id];
    $('row-status').textContent = '수정 중 · 다시 검토 완료를 눌러 주세요.';
    $('progress').textContent = `${index+1} / ${data.rows.length} · 완료 ${Object.keys(reviews).length}`;
  }
  for (const [key] of questions) $(key).onchange = changed;
  $('comment').oninput = changed;
  $('complete').onclick = () => {
    try {
      draft(); const row = data.rows[index], entry = drafts[row.row_id];
      reviews[row.row_id] = finishReview(entry.answers,entry.comment,$('reviewer').value,$('reviewer-role').value,new Date().toISOString());
      $('message').textContent = '검토를 반영했습니다. 파일로 남기려면 내보내기를 눌러 주세요.'; render();
    } catch (error) {
      $('message').textContent = error.message;
      if (!$('reviewer').value.trim() || !$('reviewer-role').value) $('reviewer-settings').open = true;
    }
  };
  $('download').onclick = () => {
    try {
      const value = exportReviews(data,reviews,$('reviewer').value,$('reviewer-role').value,new Date().toISOString());
      const url = URL.createObjectURL(new Blob([JSON.stringify(value,null,2)],{type:'application/json'}));
      const link = document.createElement('a'); link.href = url; link.download = 'little-agora-human-review.json'; link.click();
      setTimeout(() => URL.revokeObjectURL(url),1000);
      $('message').textContent = `완료한 ${value.reviewed_count}건을 포함해 내보냈습니다. 미완료 입력은 평가 결과에 포함하지 않습니다.`;
    } catch (error) {$('message').textContent = error.message;}
  };
  render();
  $('review-app').hidden = false;
  $('static-review').hidden = true;
}
