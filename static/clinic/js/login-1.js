(function () {
    "use strict";

    var username = document.getElementById("id_username");
    var password = document.getElementById("id_password");
    var buttons = document.querySelectorAll("[data-role-login]");
    var i;
    if (!username) return;

    function bind(button) {
        if (!button || !button.addEventListener) return;
        button.addEventListener("click", function () {
            var role = button.getAttribute("data-role-login") || "";
            username.value = role;
            if (password && password.focus) password.focus();
        });
    }

    for (i = 0; i < buttons.length; i += 1) {
        bind(buttons[i]);
    }
})();
