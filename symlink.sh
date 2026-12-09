CONFIG=$HOME/dev/config

function make_symlink {
    target="$CONFIG/$1"
    name="$HOME/$2"
    mkdir -p $(dirname "$name")
    if [[ -L "$name" ]]; then
        if [[ $(readlink -f "$name") != $target ]]; then
            echo "Deleting previously existing symlink: $target"
            rm $name
            ln -s "$target" "$name"
        fi
    elif [[ ! -a "$name" ]]; then
        echo "$target\t\t -> $name"
        ln -s "$target" "$name"
    else
        echo "File already exists: $name"
    fi
}

make_symlink i3/config .i3/config
if [[ $(hostname) == laptop ]]; then
    make_symlink screenlayout/wait-for-dock.sh .config/autorandr/predetect.d/wait-for-dock
fi
make_symlink i3/i3status.conf .config/i3status/config
make_symlink bash/bashrc .bashrc
make_symlink kitty/kitty.conf .config/kitty/kitty.conf
make_symlink i3/picom_config .i3/picom_config
make_symlink git/config .config/git/config
make_symlink code/settings.json .config/Code/User/settings.json
make_symlink zsh/zshrc.sh .config/zsh/.zshrc # ZDOTDIR
make_symlink zsh/zshenv .zshenv
make_symlink theme/gtk-4.0/assets .config/gtk-4.0/assets
make_symlink theme/gtk-4.0/gtk.css .config/gtk-4.0/gtk.css
make_symlink theme/gtk-4.0/gtk-dark.css .config/gtk-4.0/gtk-dark.css
make_symlink theme/gtk-4.0/settings.ini .config/gtk-4.0/settings.ini
make_symlink theme/gtk-3.0/assets .config/gtk-3.0/assets
make_symlink theme/gtk-3.0/gtk.css .config/gtk-3.0/gtk.css
make_symlink theme/gtk-3.0/gtk-dark.css .config/gtk-3.0/gtk-dark.css
make_symlink theme/gtk-3.0/settings.ini .config/gtk-3.0/settings.ini
make_symlink gemini/settings.json .gemini/settings.json
make_symlink desktop/background-image .background-image
make_symlink claude/.claude.json .claude.json
make_symlink xdg/user-dirs.dirs .config/user-dirs.dirs
make_symlink xdg/user-dirs.conf .config/user-dirs.conf
make_symlink flameshot/flameshot.ini .config/flameshot/flameshot.ini

# Do not symlink .config/syncthing into this repository. It contains the
# machine-specific private device key, certificates, GUI API key, and mutable
# state. Safe shared Syncthing settings are declared in nixos/configuration.nix.
