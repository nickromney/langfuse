// Run inside the web pod: credentials are read from its environment.
const crypto = require('crypto');
const http = require('http');
const env = process.env;
// ListObjectsV2 pages are capped at 1000; continue until all keys are counted.
function page(token, total) {
const url = new URL(`${env.LANGFUSE_S3_EVENT_UPLOAD_ENDPOINT}/${env.LANGFUSE_S3_EVENT_UPLOAD_BUCKET}`);
url.search = `?${token ? `continuation-token=${encodeURIComponent(token)}&` : ''}list-type=2&max-keys=1000&prefix=events%2F`;
const now = new Date().toISOString().replace(/[:-]|\.\d{3}/g, '');
const day = now.slice(0, 8);
const region = env.LANGFUSE_S3_EVENT_UPLOAD_REGION;
const hash = value => crypto.createHash('sha256').update(value).digest('hex');
const mac = (key, value) => crypto.createHmac('sha256', key).update(value).digest();
const payload = hash('');
const headers = `host:${url.host}\nx-amz-content-sha256:${payload}\nx-amz-date:${now}\n`;
const signed = 'host;x-amz-content-sha256;x-amz-date';
const canonical = ['GET', url.pathname, url.search.slice(1), headers, signed, payload].join('\n');
const scope = `${day}/${region}/s3/aws4_request`;
const key = mac(mac(mac(mac(`AWS4${env.LANGFUSE_S3_EVENT_UPLOAD_SECRET_ACCESS_KEY}`, day), region), 's3'),
  'aws4_request');
const signature = crypto.createHmac('sha256', key)
  .update(['AWS4-HMAC-SHA256', now, scope, hash(canonical)].join('\n')).digest('hex');
const authorization = `AWS4-HMAC-SHA256 Credential=${env.LANGFUSE_S3_EVENT_UPLOAD_ACCESS_KEY_ID}/${scope}, ` +
  `SignedHeaders=${signed}, Signature=${signature}`;
http.get(url, { headers: {
  'x-amz-date': now,
  'x-amz-content-sha256': payload,
  Authorization: authorization,
} }, response => {
  let body = '';
  response.on('data', chunk => { body += chunk; });
  response.on('end', () => {
    const count = (body.match(/<Key>/g) || []).length;
    if (response.statusCode !== 200) process.exit(1);
    const next = body.match(/<NextContinuationToken>(.*?)<\/NextContinuationToken>/);
    if (next) page(next[1].replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>'), total + count);
    else console.log(total + count);
  });
}).on('error', () => process.exit(1));

}
page(null, 0);
