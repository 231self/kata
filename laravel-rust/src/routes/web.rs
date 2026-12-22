use laravel::prelude::*;

use crate::http::handlers::welcome;

pub fn routes(route: &mut Router) {
    route.get("/", welcome::show);
    route.get("/build/{*path}", crate::assets::build_asset);
    route.get("/favicon.ico", crate::assets::favicon);
    route.get("/robots.txt", crate::assets::robots);

    route.fallback(async || laravel::abort(404));
}
