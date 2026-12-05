#pragma once

#include <SDL.h>
#include <SDL_image.h>
#include <SDL_ttf.h>

#include "guide_resources.hpp"

#include <algorithm>
#include <array>
#include <filesystem>
#include <map>
#include <memory>
#include <stdexcept>
#include <string>
#include <tuple>

namespace opente3 {

enum class FontFace { EncoreLight, EncoreThin, GuideLight, GuideThin };

class Renderer {
public:
    Renderer(const std::filesystem::path& assets, bool software) : fontsPath_(assets / "fonts") {
        SDL_SetMainReady();
        if (SDL_Init(SDL_INIT_VIDEO | SDL_INIT_GAMECONTROLLER) != 0) {
            throw std::runtime_error(SDL_GetError());
        }
        if (TTF_Init() != 0) {
            SDL_Quit();
            throw std::runtime_error(TTF_GetError());
        }
        SDL_SetHint(SDL_HINT_RENDER_SCALE_QUALITY, "1");
        window_.reset(SDL_CreateWindow("OpenTE3", SDL_WINDOWPOS_CENTERED, SDL_WINDOWPOS_CENTERED,
                                       1280, 720, SDL_WINDOW_RESIZABLE | SDL_WINDOW_ALLOW_HIGHDPI));
        if (window_) {
            if (!software) {
                renderer_.reset(SDL_CreateRenderer(window_.get(), -1,
                    SDL_RENDERER_ACCELERATED | SDL_RENDERER_PRESENTVSYNC));
            }
            if (!renderer_) {
                renderer_.reset(SDL_CreateRenderer(window_.get(), -1, SDL_RENDERER_SOFTWARE));
            }
        }
        if (!renderer_) {
            const std::string error = SDL_GetError();
            window_.reset();
            TTF_Quit();
            SDL_Quit();
            throw std::runtime_error(error);
        }
        SDL_RenderSetLogicalSize(renderer_.get(), 1280, 720);
        SDL_SetRenderDrawBlendMode(renderer_.get(), SDL_BLENDMODE_BLEND);
    }

    ~Renderer() {
        textures_.clear();
        fonts_.clear();
        renderer_.reset();
        window_.reset();
        TTF_Quit();
        SDL_Quit();
    }

    SDL_Window* window() const { return window_.get(); }
    SDL_Renderer* native() const { return renderer_.get(); }

    void clear(SDL_Color color) {
        SDL_SetRenderDrawColor(native(), color.r, color.g, color.b, color.a);
        SDL_RenderClear(native());
    }

    void box(SDL_Rect area, SDL_Color color) {
        if (area.w <= 0 || area.h <= 0) return;
        SDL_SetRenderDrawColor(native(), color.r, color.g, color.b, color.a);
        SDL_RenderFillRect(native(), &area);
    }

    void line(const std::string& value, SDL_Rect area, int size, SDL_Color color,
              FontFace face = FontFace::EncoreLight) {
        if (value.empty() || area.w <= 0 || area.h <= 0) return;
        auto* font = openFont(face, size);
        auto display = value;
        int width = 0;
        if (TTF_SizeUTF8(font, display.c_str(), &width, nullptr) == 0 && width > area.w) {
            constexpr const char* ellipsis = "…";
            do {
                do {
                    const auto byte = static_cast<unsigned char>(display.back());
                    display.pop_back();
                    if ((byte & 0xc0) != 0x80) break;
                } while (!display.empty());
                TTF_SizeUTF8(font, (display + ellipsis).c_str(), &width, nullptr);
            } while (!display.empty() && width > area.w);
            if (width > area.w) return;
            display += ellipsis;
        }
        paint(display, area, size, color, face, false);
    }

    void paragraph(const std::string& value, SDL_Rect area, int size, SDL_Color color,
                   FontFace face = FontFace::EncoreLight) {
        if (!value.empty() && area.w > 0 && area.h > 0) paint(value, area, size, color, face, true);
    }

    void screenshot(const std::string& path) {
        int width, height;
        SDL_GetRendererOutputSize(native(), &width, &height);
        const std::unique_ptr<SDL_Surface, decltype(&SDL_FreeSurface)> surface(
            SDL_CreateRGBSurfaceWithFormat(0, width, height, 32, SDL_PIXELFORMAT_RGBA32), SDL_FreeSurface);
        if (!surface || SDL_RenderReadPixels(native(), nullptr, surface->format->format,
                                             surface->pixels, surface->pitch) != 0) {
            throw std::runtime_error(SDL_GetError());
        }
        if (IMG_SavePNG(surface.get(), path.c_str()) != 0) {
            throw std::runtime_error(IMG_GetError());
        }
    }

private:
    template<class T, void (*Release)(T*)>
    using Resource = std::unique_ptr<T, decltype(Release)>;

    using TextureKey = std::tuple<FontFace, int, Uint32, int, std::string>;
    Resource<SDL_Window, SDL_DestroyWindow> window_{nullptr, SDL_DestroyWindow};
    Resource<SDL_Renderer, SDL_DestroyRenderer> renderer_{nullptr, SDL_DestroyRenderer};
    std::filesystem::path fontsPath_;
    std::map<std::pair<FontFace, int>, Resource<TTF_Font, TTF_CloseFont>> fonts_;
    std::map<TextureKey, Resource<SDL_Texture, SDL_DestroyTexture>> textures_;

    TTF_Font* openFont(FontFace face, int size) {
        static constexpr std::array<const char*, 4> names{
            te3resources::encoreLight, te3resources::encoreThin,
            te3resources::guideLight, te3resources::guideThin,
        };
        const auto key = std::make_pair(face, size);
        auto font = fonts_.find(key);
        if (font == fonts_.end()) {
            const auto path = fontsPath_ / names[static_cast<size_t>(face)];
            Resource<TTF_Font, TTF_CloseFont> loaded(TTF_OpenFont(path.u8string().c_str(), size), TTF_CloseFont);
            if (!loaded) {
                throw std::runtime_error("Cannot load font " + path.u8string() + ": " + TTF_GetError());
            }
            font = fonts_.emplace(key, std::move(loaded)).first;
        }
        return font->second.get();
    }

    void paint(const std::string& value, SDL_Rect area, int size, SDL_Color color,
               FontFace face, bool wrap) {
        const auto rgba = (Uint32{color.r} << 24) | (Uint32{color.g} << 16) |
                          (Uint32{color.b} << 8) | Uint32{color.a};
        TextureKey key{face, size, rgba, wrap ? area.w : 0, value};
        auto found = textures_.find(key);
        if (found == textures_.end()) {
            if (textures_.size() >= 192) textures_.clear();
            auto* font = openFont(face, size);
            const std::unique_ptr<SDL_Surface, decltype(&SDL_FreeSurface)> surface(
                wrap ? TTF_RenderUTF8_Blended_Wrapped(font, value.c_str(), color, area.w)
                     : TTF_RenderUTF8_Blended(font, value.c_str(), color), SDL_FreeSurface);
            if (!surface) return;
            Resource<SDL_Texture, SDL_DestroyTexture> created(
                SDL_CreateTextureFromSurface(native(), surface.get()), SDL_DestroyTexture);
            if (!created) return;
            found = textures_.emplace(std::move(key), std::move(created)).first;
        }

        int width, height;
        SDL_QueryTexture(found->second.get(), nullptr, nullptr, &width, &height);
        const int top = wrap ? area.y : area.y + std::max(0, (area.h - height) / 2);
        const SDL_Rect dst{area.x, top, width, height};
        SDL_RenderSetClipRect(native(), &area);
        SDL_RenderCopy(native(), found->second.get(), nullptr, &dst);
        SDL_RenderSetClipRect(native(), nullptr);
    }
};

}

