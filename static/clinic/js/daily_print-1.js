(function () {
            function getQueryParam(name) {
                var query = window.location.search || "";
                var parts = query.replace(/^\?/, "").split("&");
                var i;
                for (i = 0; i < parts.length; i += 1) {
                    var pair = parts[i].split("=");
                    if (decodeURIComponent(pair[0] || "") === name) {
                        return decodeURIComponent((pair[1] || "").replace(/\+/g, " "));
                    }
                }
                return "";
            }

            if (getQueryParam("auto") === "1") {
                window.setTimeout(function () { window.print(); }, 250);
            }
        })();
