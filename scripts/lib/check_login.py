"""Sign in to Langfuse, or test a saved session. Used by scripts/verify.sh.

check_login.py login BASE EMAIL JAR    password on stdin; saves the session in JAR
check_login.py session BASE EMAIL JAR  exit 0 if JAR is still signed in, 1 if not
"""
import http.cookiejar
import json
import sys
import urllib.error
import urllib.parse
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    # Langfuse redirects to its public URL, which is not the port-forward.
    def redirect_request(self, *args):
        return None


def main():
    action, base, email, jar_path = sys.argv[1:]
    jar = http.cookiejar.MozillaCookieJar(jar_path)
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), NoRedirect)

    def call(path, form=None):
        data = urllib.parse.urlencode(form).encode() if form else None
        return opener.open(base + path, data=data, timeout=15).read()

    if action == 'login':
        token = json.loads(call('/api/auth/csrf'))['csrfToken']
        try:
            call('/api/auth/callback/credentials', {
                'csrfToken': token, 'email': email, 'password': sys.stdin.read(), 'json': 'true'})
        except urllib.error.HTTPError as error:
            # 401 is a refused password and 302 a redirect; the session decides.
            if error.code not in (302, 401):
                raise
        jar.save(ignore_discard=True, ignore_expires=True)
    else:
        jar.load(ignore_discard=True, ignore_expires=True)
    session = json.loads(call('/api/auth/session')) or {}
    return 0 if ((session.get('user') or {}).get('email') == email) else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as error:  # not a refusal: the check itself could not run
        print(type(error).__name__, error, file=sys.stderr)
        sys.exit(2)
