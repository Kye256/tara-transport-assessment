/**
 * TARA: say so when the session has ended.
 * The appraisal lives in this page, so reloading would lose it. Signing in again in another tab lets it go on here.
 */
(function () {
    var send = window.fetch;

    function bar(show) {
        var shown = document.getElementById('signed-out-bar');
        if (!show) {
            if (shown) shown.remove();
            return;
        }
        if (shown) return;
        shown = document.createElement('div');
        shown.id = 'signed-out-bar';
        shown.setAttribute('role', 'alert');
        shown.append('You have been signed out. Your work is still on this page. ');
        var link = document.createElement('a');
        link.href = '/login';
        link.target = '_blank';
        link.textContent = 'Sign in in a new tab';
        shown.append(link, ', then come back here and repeat your last step.');
        document.body.append(shown);
    }

    window.fetch = function () {
        return send.apply(this, arguments).then(function (answer) {
            if (answer.url.indexOf('/_dash-update-component') !== -1) bar(answer.status === 401);
            return answer;
        });
    };
})();
