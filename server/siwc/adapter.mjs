// Chat Completions is only the internal Home transport shape. Wire requests use Responses.
export function responseBody(body) {
  const input = [];
  for (const message of body.messages) {
    if (message._responses_output) {
      input.push(...message._responses_output);
    } else if (message.role === 'tool') {
      input.push({type: 'function_call_output', call_id: message.tool_call_id, output: message.content});
    } else {
      const role = message.role === 'system' ? 'developer' : message.role;
      const content = Array.isArray(message.content) ? message.content.map(part => {
        if (part.type === 'image_url') return {type:'input_image', image_url:part.image_url.url};
        return {type:role === 'assistant' ? 'output_text' : 'input_text', text:part.text};
      }) : message.content;
      input.push({role, content});
    }
  }
  const tools = (body.tools || []).map(tool => ({type:'function', ...tool.function, strict:false}));
  return {model:body.model, input, store:false, stream:true,
    include:['reasoning.encrypted_content'],
    ...(tools.length ? {tools:[{type:'namespace', name:'home', description:'Home capabilities', tools}]} : {}),
    ...(body.tool_choice ? {tool_choice:body.tool_choice} : {}),
    ...(body.reasoning_effort ? {reasoning:{effort:body.reasoning_effort}} : {})};
}

export function chatResponse(response) {
  const output = response.output || [];
  const calls = output.filter(item => item.type === 'function_call').map(item => ({
    id:item.call_id, type:'function', function:{name:item.name.replace(/^home\./, ''), arguments:item.arguments},
  }));
  const text = output.filter(item => item.type === 'message').flatMap(item => item.content || [])
    .filter(item => item.type === 'output_text').map(item => item.text).join('');
  return {model:response.model, usage:response.usage,
    choices:[{finish_reason:calls.length ? 'tool_calls' : 'stop', message:{content:text,
      tool_calls:calls, _responses_output:output}}]};
}
